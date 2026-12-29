import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { MessageActionBar } from "@/components/chat/MessageActionBar";
import { GroupsHomeView } from "@/features/groups/GroupsHomeView";
import { ProjectsHomeView } from "@/features/projects/ProjectsHomeView";
import { WorkflowsHomeView } from "@/features/workflows/WorkflowsHomeView";
import type { AuthSession, GroupItem, MessageItem, ProjectItem, WorkflowItem } from "@/lib/api";
import {
  getPrimaryNavSection,
  parseWorkspaceRoute,
  workspaceRouteToUrl,
} from "@/lib/navigation";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_alice",
  email: "alice@example.com",
  displayName: "Alice",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

const GROUPS_FIXTURE: GroupItem[] = [
  {
    group_id: "grp_1",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    conversation_id: "conv_grp_1",
    default_branch_id: "br_grp_1",
    name: "核心研发群",
    description: "需求评审与架构协作",
    default_agent_id: "gag_1",
    knowledge_space_ids: [],
    connector_ids: [],
    max_collab_rounds: 4,
    max_concurrency: 2,
    max_delegation_depth: 2,
    token_budget: 120000,
    archived: false,
    created_by: "usr_alice",
    created_at: "2026-12-14T01:00:00Z",
    updated_at: "2026-12-14T05:00:00Z",
    agent_count: 3,
    member_count: 2,
    last_message_preview: "已完成接口方案对齐",
    last_message_sender: "架构师",
    last_activity_at: "2026-12-14T05:05:00Z",
    running_agent_count: 2,
    waiting_action_count: 0,
  },
  {
    group_id: "grp_arch",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    conversation_id: "conv_grp_2",
    default_branch_id: "br_grp_2",
    name: "旧版归档群",
    description: "历史项目",
    default_agent_id: null,
    knowledge_space_ids: [],
    connector_ids: [],
    max_collab_rounds: 4,
    max_concurrency: 2,
    max_delegation_depth: 2,
    token_budget: 120000,
    archived: true,
    created_by: "usr_alice",
    created_at: "2026-11-01T01:00:00Z",
    updated_at: "2026-11-10T01:00:00Z",
    agent_count: 1,
    member_count: 1,
    last_message_preview: null,
    last_message_sender: null,
    last_activity_at: "2026-11-10T01:00:00Z",
    running_agent_count: 0,
    waiting_action_count: 0,
  },
];

const WORKFLOWS_FIXTURE: WorkflowItem[] = [
  {
    workflow_id: "wf_1",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    project_id: null,
    owner_principal_id: "usr_alice",
    visibility: "personal",
    name: "每周五项目周报",
    description: "汇总群组与知识库进展并输出周报",
    draft_dsl: { schema_version: "1.0", name: "每周五项目周报", nodes: [], edges: [] },
    latest_version_num: 2,
    published_version_id: "wfv_2",
    source_conversation_id: "conv_wf_1",
    source_branch_id: "br_wf_1",
    archived: false,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-14T04:00:00Z",
    definition_status: "published",
    node_count: 4,
    schedule_status: "active",
    trigger_type: "schedule",
    cron_expr: "0 17 * * 5",
    next_run_at: "2026-12-18T09:00:00Z",
    latest_run_id: "wfr_1",
    latest_run_status: "WAITING_APPROVAL",
    latest_run_at: "2026-12-14T04:30:00Z",
    active_run_count: 1,
    waiting_human_count: 1,
  },
  {
    workflow_id: "wf_2",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    project_id: null,
    owner_principal_id: "usr_alice",
    visibility: "personal",
    name: "竞品调研草稿",
    description: "自动检索并整理竞品更新",
    draft_dsl: { schema_version: "1.0", name: "竞品调研草稿", nodes: [], edges: [] },
    latest_version_num: 0,
    published_version_id: null,
    source_conversation_id: null,
    source_branch_id: null,
    archived: false,
    created_at: "2026-12-12T01:00:00Z",
    updated_at: "2026-12-13T04:00:00Z",
    definition_status: "draft",
    node_count: 3,
    schedule_status: "none",
    trigger_type: "manual",
    cron_expr: null,
    next_run_at: null,
    latest_run_id: null,
    latest_run_status: null,
    latest_run_at: null,
    active_run_count: 0,
    waiting_human_count: 0,
  },
];

describe("Workspace route parsing & URL serialization", () => {
  it("parses all dedicated primary and detail routes plus legacy deep links", () => {
    expect(parseWorkspaceRoute("/chat/new", "")).toEqual({ kind: "chat-new" });
    expect(parseWorkspaceRoute("/chat/conv_123", "branch=br_9")).toEqual({
      kind: "chat",
      conversationId: "conv_123",
      branchId: "br_9",
    });
    expect(parseWorkspaceRoute("/library", "")).toEqual({ kind: "library" });
    expect(parseWorkspaceRoute("/projects", "")).toEqual({ kind: "projects" });
    expect(parseWorkspaceRoute("/groups", "")).toEqual({ kind: "groups" });
    expect(parseWorkspaceRoute("/groups/join/inv_tok_99", "")).toEqual({
      kind: "group-join",
      token: "inv_tok_99",
    });
    expect(parseWorkspaceRoute("/groups/grp_42", "")).toEqual({ kind: "group", groupId: "grp_42" });
    expect(parseWorkspaceRoute("/workflows", "")).toEqual({ kind: "workflows" });
    expect(parseWorkspaceRoute("/workflows/wf_99", "run=wfr_1")).toEqual({
      kind: "workflow",
      workflowId: "wf_99",
      runId: "wfr_1",
    });

    // Legacy query-string compatibility
    expect(parseWorkspaceRoute("/", "?view=library")).toEqual({ kind: "library" });
    expect(parseWorkspaceRoute("/", "?conv=c1&branch=b1")).toEqual({
      kind: "chat",
      conversationId: "c1",
      branchId: "b1",
    });

    expect(workspaceRouteToUrl({ kind: "projects" })).toBe("/projects");
    expect(workspaceRouteToUrl({ kind: "groups" })).toBe("/groups");
    expect(workspaceRouteToUrl({ kind: "group-join", token: "inv_tok_99" })).toBe("/groups/join/inv_tok_99");
    expect(workspaceRouteToUrl({ kind: "group", groupId: "grp_42" })).toBe("/groups/grp_42");
    expect(workspaceRouteToUrl({ kind: "workflows" })).toBe("/workflows");
    expect(workspaceRouteToUrl({ kind: "workflow", workflowId: "wf_99", runId: "wfr_1" })).toBe(
      "/workflows/wf_99?run=wfr_1",
    );

    expect(getPrimaryNavSection({ kind: "group", groupId: "grp_42" })).toBe("groups");
    expect(getPrimaryNavSection({ kind: "workflow", workflowId: "wf_99", runId: null })).toBe("workflows");
    expect(getPrimaryNavSection({ kind: "projects" })).toBe("projects");
    expect(getPrimaryNavSection({ kind: "library" })).toBe("library");
    expect(getPrimaryNavSection({ kind: "chat-new" })).toBe("chat");
  });
});

describe("Dedicated GroupsHomeView & WorkflowsHomeView", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders GroupsHomeView with real counts, running agents, archive filter, and direct row navigation", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(GROUPS_FIXTURE), { status: 200 }),
    );
    const onSelectGroup = vi.fn();
    const onTogglePin = vi.fn();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <GroupsHomeView
          session={SESSION}
          pinnedGroupIds={["grp_1"]}
          onTogglePin={onTogglePin}
          onSelectGroup={onSelectGroup}
          onCreateGroup={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("group-list-item-grp_1")).toBeInTheDocument();
    });

    const row = screen.getByTestId("group-list-item-grp_1");
    expect(row).toHaveTextContent("核心研发群");
    expect(row).toHaveTextContent("3 Agent · 2 成员");
    expect(row).not.toHaveTextContent("2 个 Agent 执行中");
    expect(row).toHaveTextContent("架构师：已完成接口方案对齐");

    // Archived group hidden under "全部" tab until switched to "已归档"
    expect(screen.queryByTestId("group-list-item-grp_arch")).not.toBeInTheDocument();

    fireEvent.click(row);
    expect(onSelectGroup).toHaveBeenCalledWith("grp_1");

    // Unified Pin + More (...) actions and pagination footer are present
    const moreBtn = screen.getByRole("button", { name: "更多群聊操作" });
    fireEvent.click(moreBtn);
    const menu = screen.getByRole("menu", { name: "群聊操作菜单" });
    expect(menu).toHaveTextContent("取消置顶");
    expect(menu).toHaveTextContent("重命名");
    expect(menu).toHaveTextContent("归档");
    expect(menu).toHaveTextContent("管理群聊");
    fireEvent.keyDown(document, { key: "Escape" });
    const groupsPagination = screen.getByTestId("groups-pagination");
    expect(groupsPagination).toHaveTextContent("共 1 项");

    // Outer section does not scroll globally; only the inner list region scrolls under a top fade mask
    const groupsView = screen.getByTestId("groups-home-view");
    const groupsFade = screen.getByTestId("groups-scroll-fade-mask");
    const groupsScroller = screen.getByTestId("groups-scroll-container");
    expect(groupsView).toHaveClass("overflow-hidden");
    expect(groupsView).not.toHaveClass("overflow-y-auto");
    expect(groupsFade.style.maskImage).toContain("linear-gradient");
    expect(groupsScroller).toContainElement(row);
    expect(groupsScroller).not.toContainElement(screen.getByTestId("groups-home-create-btn"));
    expect(groupsScroller).not.toContainElement(groupsPagination);

    fireEvent.click(screen.getByRole("tab", { name: /已归档/ }));
    expect(screen.getByTestId("group-list-item-grp_arch")).toBeInTheDocument();
  });

  it("shows 管理群聊 in GroupsHomeView more menu strictly for group creator and hides it for non-creators", async () => {
    const otherGroup: GroupItem = {
      ...GROUPS_FIXTURE[0],
      group_id: "grp_other",
      name: "他人的协作群",
      created_by: "usr_bob",
    };
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify([GROUPS_FIXTURE[0], otherGroup]), { status: 200 }),
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <GroupsHomeView
          session={{ ...SESSION, tenantId: "ten_creator_check" }}
          pinnedGroupIds={[]}
          onTogglePin={vi.fn()}
          onSelectGroup={vi.fn()}
          onCreateGroup={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("group-list-item-grp_other")).toBeInTheDocument();
    });

    // Non-creator row more menu does NOT show 管理群聊
    const otherActions = screen.getByTestId("list-row-actions-grp_other");
    const otherMoreBtn = otherActions.querySelector('button[aria-label="更多群聊操作"]') as HTMLButtonElement;
    fireEvent.click(otherMoreBtn);
    expect(screen.getByTestId("list-row-menu-grp_other")).not.toHaveTextContent("管理群聊");
    fireEvent.keyDown(document, { key: "Escape" });

    // Creator row more menu DOES show 管理群聊
    const ownActions = screen.getByTestId("list-row-actions-grp_1");
    const ownMoreBtn = ownActions.querySelector('button[aria-label="更多群聊操作"]') as HTMLButtonElement;
    fireEvent.click(ownMoreBtn);
    expect(screen.getByTestId("list-row-menu-grp_1")).toHaveTextContent("管理群聊");
  });

  it("renders WorkflowsHomeView separating definition, schedule, and run states plus filters", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(WORKFLOWS_FIXTURE), { status: 200 }),
    );
    const onSelectWorkflow = vi.fn();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <WorkflowsHomeView
          session={SESSION}
          pinnedWorkflowIds={[]}
          onTogglePin={vi.fn()}
          onSelectWorkflow={onSelectWorkflow}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("workflow-list-item-wf_1")).toBeInTheDocument();
    });

    const wf1 = screen.getByTestId("workflow-list-item-wf_1");
    expect(wf1).toHaveAttribute("data-definition-status", "published");
    expect(wf1).toHaveAttribute("data-schedule-status", "active");
    expect(wf1).toHaveAttribute("data-latest-run-status", "WAITING_APPROVAL");
    expect(screen.getByTestId("workflow-status-badge-wf_1")).toHaveTextContent("已发布");
    expect(screen.getByTestId("workflow-version-badge-wf_1")).toHaveTextContent("v2");
    expect(wf1).toHaveTextContent("4 个节点");
    expect(wf1).toHaveTextContent("等待人工处理");

    const wf2 = screen.getByTestId("workflow-list-item-wf_2");
    expect(wf2).toHaveAttribute("data-definition-status", "draft");
    expect(wf2).toHaveAttribute("data-schedule-status", "none");
    expect(screen.getByTestId("workflow-status-badge-wf_2")).toHaveTextContent("草稿");
    expect(wf2).toHaveTextContent("手动触发");

    // Filter to "进行中" -> shows only wf_1
    fireEvent.click(screen.getByRole("tab", { name: /进行中/ }));
    expect(screen.getByTestId("workflow-list-item-wf_1")).toBeInTheDocument();
    expect(screen.queryByTestId("workflow-list-item-wf_2")).not.toBeInTheDocument();

    fireEvent.click(wf1);
    expect(onSelectWorkflow).toHaveBeenCalledWith("wf_1");

    // Unified Pin + More (...) menu includes 执行设置 and pagination footer on Workflows list
    const wfMoreBtn = screen.getByRole("button", { name: "更多工作流操作" });
    fireEvent.click(wfMoreBtn);
    const wfMenu = screen.getByRole("menu", { name: "工作流操作菜单" });
    expect(wfMenu).toHaveTextContent("置顶");
    expect(wfMenu).toHaveTextContent("重命名");
    expect(wfMenu).toHaveTextContent("归档");
    expect(wfMenu).toHaveTextContent("执行设置");
    const wfPagination = screen.getByTestId("workflows-pagination");
    expect(wfPagination).toHaveTextContent("共 1 项");

    // Outer section does not scroll globally; only the inner list region scrolls under a top fade mask
    const wfView = screen.getByTestId("workflows-home-view");
    const wfFade = screen.getByTestId("workflows-scroll-fade-mask");
    const wfScroller = screen.getByTestId("workflows-scroll-container");
    expect(wfView).toHaveClass("overflow-hidden");
    expect(wfView).not.toHaveClass("overflow-y-auto");
    expect(wfFade.style.maskImage).toContain("linear-gradient");
    expect(wfScroller).toContainElement(wf1);
    expect(wfScroller).not.toContainElement(screen.getByTestId("workflows-home-create-btn"));
    expect(wfScroller).not.toContainElement(wfPagination);
  });

  it("keeps copy and more buttons persistently visible (not opacity-0) and portals More menu to document.body", () => {
    const msg: MessageItem = {
      node_id: "n_1",
      branch_id: "br_1",
      role: "assistant",
      content: "测试普通对话消息",
      run_id: "run_1",
      attachments: [],
      created_at: "2026-12-14T05:00:00Z",
    };

    render(
      <MessageActionBar
        msg={msg}
        timestamp={{ label: "13:00", full: "2026-12-14 13:00:00" }}
        onFork={vi.fn()}
        onInspectExecution={vi.fn()}
        onShowInfo={vi.fn()}
      />,
    );

    const copyBtn = screen.getByRole("button", { name: "复制消息" });
    const moreBtn = screen.getByRole("button", { name: "更多操作" });
    expect(copyBtn).not.toHaveClass("opacity-0");
    expect(moreBtn).not.toHaveClass("opacity-0");

    fireEvent.click(moreBtn);
    const menu = screen.getByRole("menu", { name: "消息更多操作" });
    expect(menu.parentElement).toBe(document.body);
  });

  it("renders ProjectsHomeView with project items, counts, and create/open callbacks", async () => {
    const projectsFixture: ProjectItem[] = [
      {
        project_id: "prj_1",
        tenant_id: "ten_1",
        workspace_id: "ws_1",
        name: "示例研发项目",
        description: "研发交付与协同工作空间",
        my_role: "project_owner",
      },
      {
        project_id: "prj_2",
        tenant_id: "ten_1",
        workspace_id: "ws_1",
        name: "已归档项目",
        description: "历史归档",
        archived: true,
        my_role: "project_admin",
      },
    ];
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(projectsFixture), { status: 200 }),
    );
    const onCreateProject = vi.fn();
    const onOpenProject = vi.fn();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <ProjectsHomeView
          session={SESSION}
          conversations={[]}
          groups={[]}
          workflows={[]}
          onCreateProject={onCreateProject}
          onOpenProject={onOpenProject}
          onOpenProjectSettings={vi.fn()}
          onNewChatInProject={vi.fn()}
          onProjectsChanged={vi.fn()}
        />
      </QueryClientProvider>,
    );

    const row = await screen.findByTestId("project-list-item-prj_1");
    expect(row).toHaveTextContent("示例研发项目");
    expect(row).toHaveTextContent("所有者");
    expect(screen.queryByTestId("project-list-item-prj_2")).not.toBeInTheDocument();

    fireEvent.click(row);
    expect(onOpenProject).toHaveBeenCalledWith("prj_1");

    fireEvent.click(screen.getByTestId("projects-home-create-btn"));
    expect(onCreateProject).toHaveBeenCalledTimes(1);
  });
});
