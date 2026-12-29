import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ManagedComposerVeil } from "@/components/chat/ManagedTakeoverOverlay";
import { PromptBox } from "@/components/ui/prompt-box";
import { GroupActivityPanel } from "@/features/groups/GroupActivityPanel";
import { buildAgentToneMap } from "@/features/groups/agentAvatar";
import type { AuthSession, GroupAgentItem, ManagedSessionItem } from "@/lib/api";

const session: AuthSession = {
  token: "tok",
  tenantId: "ten_1",
  principalId: "usr_1",
  workspaceId: "ws_1",
  email: "dev@example.com",
  displayName: "Dev User",
};

const agents: GroupAgentItem[] = [
  {
    agent_id: "ag_researcher",
    group_id: "grp_1",
    name: "研究员",
    avatar: "bot",
    role_description: "资料调研",
    model_id: "default",
    skill_ids: [],
    connector_ids: [],
    knowledge_space_ids: [],
    max_tokens: 60000,
    is_default: true,
    enabled: true,
    created_at: "2026-12-15T00:00:00Z",
    updated_at: "2026-12-15T00:00:00Z",
  },
];

const managedSessions: ManagedSessionItem[] = [
  {
    conversation_id: "conv_m1",
    branch_id: "br_m1",
    project_id: "prj_alpha",
    title: "Q3 竞品架构调研",
    manager_kind: "group_agent",
    manager_group_id: "grp_1",
    group_name: "核心研发群",
    manager_agent_id: "ag_researcher",
    agent_name: "研究员",
    agent_avatar: "bot",
    control_owner: "agent",
    control_principal_id: null,
    control_version: 1,
    trigger_source: "group_agent",
    session_status: "running",
    last_summary: "已检索 4 份行业技术资料",
    execution_policy: { max_runs: 12 },
    model_id: "default",
    latest_run_id: "run_m1",
    latest_run_status: "RUNNING",
    has_messages: true,
    created_at: "2026-12-16T01:00:00Z",
    updated_at: "2026-12-16T01:05:00Z",
  },
  {
    conversation_id: "conv_m2",
    branch_id: "br_m2",
    project_id: "prj_alpha",
    title: "数据库索引评估",
    manager_kind: "group_agent",
    manager_group_id: "grp_1",
    group_name: "核心研发群",
    manager_agent_id: "ag_researcher",
    agent_name: "研究员",
    agent_avatar: "bot",
    control_owner: "user",
    control_principal_id: "usr_1",
    control_version: 2,
    trigger_source: "user",
    session_status: "completed",
    last_summary: "已完成索引方案对比",
    execution_policy: { max_runs: 12 },
    model_id: "default",
    latest_run_id: "run_m2",
    latest_run_status: "COMPLETED",
    has_messages: true,
    created_at: "2026-12-16T00:30:00Z",
    updated_at: "2026-12-16T00:45:00Z",
  },
];

describe("Role-Managed Sessions UI", () => {
  it("lists managed sessions in GroupActivityPanel and opens the conversation directly on click", () => {
    const onOpenManagedSession = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <GroupActivityPanel
          session={session}
          groupId="grp_1"
          tasks={[]}
          managedSessions={managedSessions}
          agents={agents}
          messages={[]}
          agentToneMap={buildAgentToneMap(agents)}
          onJumpToMessage={vi.fn()}
          onReplyToMessage={vi.fn()}
          onOpenManagedSession={onOpenManagedSession}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByTestId("group-activity-managed-sessions")).toBeInTheDocument();
    expect(screen.getByText("Q3 竞品架构调研")).toBeInTheDocument();
    expect(screen.getByText("已检索 4 份行业技术资料")).toBeInTheDocument();
    expect(screen.getByText("已接管")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("group-managed-session-conv_m1"));
    expect(onOpenManagedSession).toHaveBeenCalledWith("conv_m1", "br_m1");
  });

  it("supports live supplemental steer instruction while streaming and allowEmpty submission in PromptBox", () => {
    const onSubmit = vi.fn();
    const onSteer = vi.fn();
    const onStop = vi.fn();

    const { rerender } = render(
      <PromptBox status="streaming" onSubmit={onSubmit} onSteer={onSteer} onStop={onStop} placeholder="补充指令" />,
    );

    // Empty input while streaming -> Stop button
    fireEvent.click(screen.getByRole("button", { name: "停止" }));
    expect(onStop).toHaveBeenCalledTimes(1);

    // Typing while streaming -> switches to supplemental instruction steer submit
    const input = screen.getByLabelText("补充指令");
    fireEvent.change(input, { target: { value: "优先核对近三个月数据" } });
    fireEvent.click(screen.getByRole("button", { name: "发送补充指令" }));
    expect(onSteer).toHaveBeenCalledWith("优先核对近三个月数据");
    expect(onSubmit).not.toHaveBeenCalled();

    // Idle with allowEmpty submits even with empty text
    rerender(<PromptBox status="idle" allowEmpty onSubmit={onSubmit} placeholder="输入任务" />);
    fireEvent.click(screen.getByRole("button", { name: "发送，长按选择思考深度" }));
    expect(onSubmit).toHaveBeenCalledWith("", expect.anything());
  });

  it("locks ONLY the composer box (no full-viewport message veil) with takeover & terminate actions", async () => {
    const onTakeover = vi.fn();
    const onTerminate = vi.fn();

    const { rerender } = render(
      <div>
        <div data-testid="messages-area">清晰的实时执行消息流</div>
        <div className="relative">
          <PromptBox disabled onSubmit={vi.fn()} placeholder="已锁定" />
          <ManagedComposerVeil
            active={true}
            mode="active"
            agentName="研究员"
            canTerminate={true}
            onTakeover={onTakeover}
            onTerminate={onTerminate}
          />
        </div>
      </div>,
    );

    // No full-viewport overlay/veil blocking messages
    expect(screen.queryByTestId("managed-takeover-overlay")).not.toBeInTheDocument();
    expect(screen.queryByTestId("managed-takeover-veil")).not.toBeInTheDocument();
    expect(screen.getByTestId("messages-area")).toBeVisible();

    // Composer-only gray-out lock with status & actions
    const composerVeil = screen.getByTestId("managed-takeover-composer-veil");
    expect(composerVeil).toBeInTheDocument();
    expect(composerVeil).toHaveAttribute("data-lock-mode", "active");
    expect(screen.getByText("研究员 正在执行任务")).toBeInTheDocument();
    expect(screen.getByText("消息区可正常滚动预览，如需直接发言请先接手会话")).toBeInTheDocument();

    const takeoverBtn = screen.getByTestId("managed-takeover-cta-btn");
    expect(takeoverBtn).toHaveTextContent("接手会话");
    expect(takeoverBtn.className).toContain("bg-neutral-900");
    fireEvent.click(takeoverBtn);
    expect(onTakeover).toHaveBeenCalledTimes(1);

    const terminateBtn = screen.getByTestId("managed-takeover-terminate-btn");
    expect(terminateBtn).toHaveTextContent("终止执行");
    expect(terminateBtn.className).toContain("rose");
    fireEvent.click(terminateBtn);
    expect(onTerminate).toHaveBeenCalledTimes(1);

    // Idle standby lock keeps composer locked without terminate button
    rerender(
      <div className="relative">
        <PromptBox disabled onSubmit={vi.fn()} placeholder="已锁定" />
        <ManagedComposerVeil
          active={true}
          mode="idle"
          agentName="研究员"
          canTerminate={false}
          onTakeover={onTakeover}
        />
      </div>,
    );
    expect(screen.getByTestId("managed-takeover-composer-veil")).toHaveAttribute("data-lock-mode", "idle");
    expect(screen.getByText("研究员 托管待命中")).toBeInTheDocument();
    expect(screen.queryByTestId("managed-takeover-terminate-btn")).not.toBeInTheDocument();

    // Exiting takeover unlocks composer cleanly
    rerender(
      <div className="relative">
        <PromptBox onSubmit={vi.fn()} placeholder="输入任务" />
        <ManagedComposerVeil active={false} onTakeover={onTakeover} />
      </div>,
    );
    await waitFor(() => {
      expect(screen.queryByTestId("managed-takeover-composer-veil")).not.toBeInTheDocument();
    });
  });
});
