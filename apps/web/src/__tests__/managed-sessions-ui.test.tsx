import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ModalHostProvider } from "@/components/modal/ModalHost";
import { SplitChatPane } from "@/components/chat/SplitChatPane";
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
  function split(branchId = "br_m1") {
    const openGroup = vi.fn();
    const openConnectors = vi.fn();
    const subscribe = vi.fn();
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <ModalHostProvider>
          <SplitChatPane session={session} paneId="p1"
            target={{ kind: "chat", conversationId: "conv_m1", branchId }} pickerModels={[]}
            selectedModelId="default" onChangeModelId={vi.fn()} onTargetChange={vi.fn()}
            onSubscribeToRun={subscribe} onOpenConnectors={openConnectors} onSelectCitation={vi.fn()} onPreviewFile={vi.fn()}
            onPreviewArtifact={vi.fn()} onOpenWorkflowCanvas={vi.fn()} onOpenGroup={openGroup} onWorkflowsChanged={vi.fn()} />
        </ModalHostProvider>
      </QueryClientProvider>,
    );

    return { openGroup, openConnectors, subscribe, client };
  }

  it("hides cached messages and controls as soon as access is revoked", async () => {
    let allowed = true;
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      if (String(url).endsWith("/conv_m1")) return allowed
        ? Response.json({ ...managedSessions[0], default_branch_id: "br_private", branches: [], session_status: "completed" })
        : Response.json({ detail: "Forbidden" }, { status: 403 });
      if (String(url).endsWith("/messages")) return Response.json([{
        node_id: "msg_a", role: "user", content: "私有执行记录", run_id: "run_m1", attachments: [],
      }]);
      return Response.json([]);
    });
    try {
      const { client } = split("br_private");
      await screen.findByText("私有执行记录");
      await screen.findByTestId("managed-session-header");
      allowed = false;
      void client.invalidateQueries({ queryKey: ["conversation-detail"] });
      await screen.findByText("会话不可用或已失去访问权限");
      expect(screen.queryByText("私有执行记录")).toBeNull();
      expect(screen.queryByTestId("managed-session-header")).toBeNull();
      expect(client.getQueryData(["messages", "br_private"])).toBeUndefined();
    } finally {
      fetch.mockRestore();
    }
  });

  it("restores the failed attempt and drops stale controls on a terminal status update", async () => {
    let status = "PAUSED";
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      if (String(url).endsWith("/conv_m1")) return Response.json({
        ...managedSessions[0], default_branch_id: "br_sync", branches: [], session_status: status.toLowerCase(),
        latest_run_id: "run_sync", latest_run_status: status, control_owner: "user", control_principal_id: session.principalId,
      });
      if (String(url).endsWith("/runs")) return Response.json([{ run_id: "run_sync", status }]);
      return Response.json([]);
    });
    try {
      const { client } = split("br_sync");
      await screen.findByRole("button", { name: "继续" });
      status = "FAILED";
      await client.invalidateQueries({ queryKey: ["conversation-detail"] });
      await screen.findByRole("button", { name: "重新生成" });
      expect(screen.queryByRole("button", { name: "继续" })).toBeNull();
      status = "CANCELLED";
      await client.invalidateQueries({ queryKey: ["conversation-detail"] });
      await waitFor(() => expect(screen.queryByRole("button", { name: "重新生成" })).toBeNull());
    } finally {
      fetch.mockRestore();
    }
  });

  it("can stop a waiting workflow after the parent chat run has ended", async () => {
    const writes: unknown[] = [];
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      if (init?.method === "POST") {
        writes.push([String(url), JSON.parse(String(init.body))]);
        return Response.json({ status: "CANCELLED" });
      }
      if (String(url).endsWith("/conv_m1")) return Response.json({
        ...managedSessions[0], default_branch_id: "br_workflow", branches: [], session_status: "waiting",
        latest_run_id: "run_wf", latest_run_status: "COMPLETED", execution_status: "RUNNING",
      });
      if (String(url).endsWith("/runs")) return Response.json([{ run_id: "run_wf", status: "COMPLETED" }]);
      return Response.json([]);
    });
    try {
      split("br_workflow");
      fireEvent.click(await screen.findByRole("button", { name: "取消工作流" }));
      await waitFor(() => expect(writes).toEqual([["/api/v1/groups/grp_1/sessions/conv_m1/control", {
        action: "cancel", expected_version: 1, expected_run_id: "run_wf", idempotency_key: expect.any(String),
      }]]));
    } finally {
      fetch.mockRestore();
    }
  });

  it("sends the displayed managed version when starting and stopping a run on a fork", async () => {
    const writes: Array<[string, unknown]> = [];
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const path = String(url);
      if (init?.method === "POST") {
        writes.push([path, JSON.parse(String(init.body))]);
        return Response.json({ run_id: "run_fork" });
      }
      if (path.endsWith("/conv_m1")) return Response.json({
        ...managedSessions[0], default_branch_id: "br_m1", branches: [], session_status: "idle",
        control_owner: "user", control_principal_id: session.principalId, control_version: 9,
      });
      return Response.json([]);
    });
    try {
      split("br_fork");
      await screen.findByText("你已接手");
      fireEvent.change(screen.getByLabelText("输入任务或添加文件"), { target: { value: "复核" } });
      fireEvent.click(screen.getByRole("button", { name: "发送，长按选择思考深度" }));
      fireEvent.click(await screen.findByRole("button", { name: "停止" }));
      await waitFor(() => expect(writes).toHaveLength(2));
      expect(writes).toEqual([
        ["/api/v1/branches/br_fork/runs", expect.objectContaining({ prompt: "复核", expected_version: 9 })],
        ["/api/v1/runs/run_fork/commands", expect.objectContaining({ command_type: "cancel", expected_version: 9 })],
      ]);
    } finally {
      fetch.mockRestore();
    }
  });

  it("shows both roles in a split and submits the displayed control version for each transfer", async () => {
    const transfers: unknown[] = [];
    const detail = { ...managedSessions[0], default_branch_id: "br_m1", branches: [], coordinator_name: "发布经理", control_version: 4 };
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const path = String(url);
      if (path.endsWith("/takeover") || path.endsWith("/redelegate")) {
        transfers.push(JSON.parse(String(init?.body)));
        detail.control_owner = path.endsWith("/takeover") ? "user" : "agent";
        detail.control_version++;
        return Response.json(detail);
      }
      return Response.json(path.endsWith("/conv_m1") ? detail : []);
    });
    try {
      const { openGroup } = split();
      fireEvent.click(await screen.findByRole("button", { name: "接手会话" }));
      fireEvent.click(await screen.findByRole("button", { name: "交回托管" }));
      await waitFor(() => expect(transfers).toEqual([{ expected_version: 4 }, { expected_version: 5 }]));
      await screen.findByText("角色托管中");
      expect(screen.getByText(/发布经理/)).toBeVisible();
      expect(screen.getByText(/执行 · 研究员/)).toBeVisible();
      fireEvent.click(screen.getByRole("button", { name: /返回群聊/ }));
      expect(openGroup).toHaveBeenCalledWith("grp_1");
    } finally {
      fetch.mockRestore();
    }
  });

  it("cancels a queued assignment before its first run starts", async () => {
    const writes: unknown[] = [];
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      if (init?.method === "POST") {
        writes.push([String(url), JSON.parse(String(init.body))]);
        return Response.json({ run_id: null, status: "CANCELLED" });
      }
      if (String(url).endsWith("/conv_m1")) return Response.json({
        ...managedSessions[0], default_branch_id: "br_queued", branches: [], latest_run_id: null, task_id: "gtk_wait",
        session_status: writes.length ? "cancelled" : "queued", control_version: 3,
      });
      return Response.json([]);
    });
    try {
      split("br_queued");
      fireEvent.click(await screen.findByRole("button", { name: "取消排队" }));
      await screen.findByText("已取消");
      expect(writes).toEqual([["/api/v1/groups/grp_1/sessions/conv_m1/control", {
        action: "cancel", expected_version: 3, expected_run_id: null, expected_task_id: "gtk_wait", idempotency_key: expect.any(String),
      }]]);
    } finally {
      fetch.mockRestore();
    }
  });

  it("refreshes a replacement run in the same session even if status stays running", async () => {
    let runId = "run_old";
    const writes: unknown[] = [];
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      if (init?.method === "POST") {
        writes.push([String(url), JSON.parse(String(init.body))]);
        return Response.json({ run_id: runId });
      }
      const completed = runId === "run_done";
      if (String(url).endsWith("/conv_m1")) return Response.json({
        ...managedSessions[0], default_branch_id: "br_replace", branches: [], latest_run_id: runId,
        session_status: completed ? "completed" : "running", control_owner: "user", control_principal_id: session.principalId,
      });
      if (String(url).endsWith("/runs")) return Response.json([{ run_id: runId, status: completed ? "COMPLETED" : "RUNNING" }]);
      if (String(url).endsWith("/messages")) return Response.json([{
        node_id: runId, role: "user", content: runId, run_id: runId, created_at: "2026-12-16T00:30:00Z", attachments: [],
      }]);
      return Response.json([]);
    });
    try {
      const { client, subscribe } = split("br_replace");
      await screen.findByText("run_old");
      await screen.findByText("你已接手");
      runId = "run_new";
      await client.invalidateQueries({ queryKey: ["conversation-detail"] });
      await waitFor(() => expect(subscribe).toHaveBeenCalledWith("run_new", "br_replace", "conv_m1"));
      await screen.findByText("run_new");
      fireEvent.change(screen.getByLabelText("输入补充指令…"), { target: { value: "继续检查" } });
      fireEvent.click(screen.getByRole("button", { name: "发送补充指令" }));
      await waitFor(() => expect(writes).toEqual([["/api/v1/groups/grp_1/sessions/conv_m1/instruct", {
        instruction: "继续检查", mode: "steer", expected_version: 1,
        expected_run_id: "run_new", idempotency_key: expect.any(String),
      }]]));
      runId = "run_done";
      await client.invalidateQueries({ queryKey: ["conversation-detail"] });
      await screen.findByText("run_done");
      await waitFor(() => expect(screen.queryByRole("button", { name: "停止" })).toBeNull());
    } finally {
      fetch.mockRestore();
    }
  });

  it("waits for explicit retry of a connector authorization in the same managed session", async () => {
    const writes: unknown[] = [];
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const path = String(url);
      if (init?.method === "POST") {
        writes.push([path, JSON.parse(String(init.body))]);
        return Response.json({ run_id: "run_connector" });
      }
      if (path.endsWith("/conv_m1")) return Response.json({
        ...managedSessions[0], default_branch_id: "br_m1", branches: [], session_status: "waiting", control_version: 7, latest_run_id: "run_connector",
      });
      if (path.endsWith("/runs")) return Response.json([{
        run_id: "run_connector", status: "WAITING_INPUT", pending_interaction: {
          kind: "connector_auth", installation_id: "ci_1", interaction_id: "int_1",
        },
      }]);
      return Response.json([]);
    });
    try {
      const { openConnectors, subscribe } = split();
      fireEvent.click(await screen.findByRole("button", { name: "打开连接器" }));
      expect(openConnectors).toHaveBeenCalledOnce();
      expect(writes).toEqual([]);
      fireEvent.click(screen.getByRole("button", { name: "授权后重试" }));
      await waitFor(() => expect(subscribe).toHaveBeenCalledWith("run_connector", "br_m1", "conv_m1"));
      expect(writes).toEqual([["/api/v1/groups/grp_1/sessions/conv_m1/control", { action: "resume", expected_version: 7, expected_run_id: "run_connector", idempotency_key: expect.any(String) }]]);
    } finally {
      fetch.mockRestore();
    }
  });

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
