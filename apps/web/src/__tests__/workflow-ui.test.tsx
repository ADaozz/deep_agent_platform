import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WorkflowCard, extractWorkflowIds } from "@/features/workflows/WorkflowCard";
import {
  WorkflowComposeBanner,
  WorkflowPromptBlock,
  parseWorkflowPromptIntent,
} from "@/features/workflows/WorkflowPromptBlock";
import type { AuthSession, WorkflowItem } from "@/lib/api";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "u@example.com",
  displayName: "Alice",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

const SAMPLE_WORKFLOW: WorkflowItem = {
  workflow_id: "wf_aaaaaaaaaaaaaaaaaaaa",
  tenant_id: "ten_1",
  workspace_id: "ws_1",
  project_id: null,
  owner_principal_id: "usr_1",
  visibility: "personal",
  name: "每周项目周报",
  description: "收集项目进展、人工审核并生成 Word 周报",
  draft_dsl: {
    schema_version: "1.0",
    name: "每周项目周报",
    nodes: [
      { id: "collect", type: "knowledge", title: "检索进展" },
      { id: "analyze", type: "llm", title: "整理风险" },
      { id: "review", type: "human_review", title: "人工确认" },
      { id: "deliver", type: "output", title: "生成周报", artifact_type: "docx" },
    ],
    edges: [
      { source: "collect", target: "analyze" },
      { source: "analyze", target: "review" },
      { source: "review", target: "deliver" },
    ],
  },
  latest_version_num: 1,
  published_version_id: "wfv_1",
  source_conversation_id: null,
  source_branch_id: null,
  archived: false,
  created_at: "2026-12-14T00:00:00Z",
  updated_at: "2026-12-14T00:00:00Z",
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("WorkflowCard (Layer 1 Conversation Card)", () => {
  it("extracts unique workflow IDs cleanly from assistant text", () => {
    expect(extractWorkflowIds("普通问答：Python GIL 是全局解释器锁")).toEqual([]);
    expect(
      extractWorkflowIds("已为你创建工作流 wf_aaaaaaaaaaaaaaaaaaaa（并关联 wf_aaaaaaaaaaaaaaaaaaaa）"),
    ).toEqual(["wf_aaaaaaaaaaaaaaaaaaaa"]);
  });

  it("renders concise step strip without raw JSON and opens Layer 2 canvas on click", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/workflows/wf_aaaaaaaaaaaaaaaaaaaa")) {
        return new Response(JSON.stringify(SAMPLE_WORKFLOW), { status: 200 });
      }
      if (url.includes("/runs")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/workflow-schedules")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });

    const onOpenCanvas = vi.fn();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <WorkflowCard session={SESSION} workflowId="wf_aaaaaaaaaaaaaaaaaaaa" onOpenCanvas={onOpenCanvas} />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("每周项目周报")).toBeInTheDocument();
    });
    expect(screen.getByText("检索进展")).toBeInTheDocument();
    expect(screen.getByText("生成周报")).toBeInTheDocument();
    expect(screen.queryByText(/schema_version/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "查看画布" }));
    expect(onOpenCanvas).toHaveBeenCalledWith("wf_aaaaaaaaaaaaaaaaaaaa", undefined);
  });

  it("parses workflow creation prompts and renders dedicated WorkflowPromptBlock & WorkflowComposeBanner", () => {
    expect(parseWorkflowPromptIntent("普通对话内容")).toBeNull();
    expect(parseWorkflowPromptIntent("帮我创建一个自动化工作流：每天早上 9 点汇总未读工单")).toEqual({
      isWorkflowIntent: true,
      body: "每天早上 9 点汇总未读工单",
    });

    const onExit = vi.fn();
    render(
      <div>
        <WorkflowComposeBanner onExit={onExit} />
        <WorkflowPromptBlock body="每天早上 9 点汇总未读工单" />
      </div>,
    );

    expect(screen.getByTestId("workflow-compose-mode")).toHaveTextContent("工作流");
    fireEvent.click(screen.getByRole("button", { name: "退出自动化工作流模式" }));
    expect(onExit).toHaveBeenCalledTimes(1);

    const block = screen.getByTestId("workflow-prompt-block");
    expect(block).toHaveTextContent("创建工作流");
    expect(block).toHaveTextContent("每天早上 9 点汇总未读工单");
  });
});

describe("Workflow detail workspace", () => {
  it("keeps a single action bar and no workflow summary in the conversation", async () => {
    const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");
    vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
      const url = String(input);
      if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c", branch_id: "b" });
      if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) return Response.json(SAMPLE_WORKFLOW);
      return Response.json([]);
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const focus = vi.fn();
    render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <ModalHostProvider>
            <WorkflowDetailView session={SESSION} workflowId={SAMPLE_WORKFLOW.workflow_id}
              isPinned={false} onTogglePin={vi.fn()} onBackToList={vi.fn()}
              onSelectCitation={vi.fn()} onFocusChange={focus} />
          </ModalHostProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await screen.findByText("通过自然语言完善此工作流");
    // Save status & validation summary sit directly beside the workflow title in the header
    const titleStatus = screen.getByTestId("workflow-title-status");
    expect(titleStatus.closest("header")).toBeTruthy();
    await waitFor(() => {
      expect(titleStatus).toHaveTextContent("已保存");
    });
    const chat = screen.getByTestId("workflow-scroll-fade-mask");
    expect(chat).not.toHaveTextContent(SAMPLE_WORKFLOW.name);
    expect(chat).not.toHaveTextContent(/个节点|无需手动拖拽/);
    const canvas = screen.getByTestId("workflow-canvas-drawer");
    expect(screen.queryByLabelText("工作流详情")).toBeNull();
    const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
    click("专注画布");
    expect(focus).toHaveBeenLastCalledWith(true);
    click("退出专注");
    click("收起画布");
    for (const name of ["试运行", "正式运行", "发布"]) {
      expect(screen.getByRole("button", { name }).closest("header")).toBeTruthy();
    }
    click("展开画布");
    expect(screen.getByTestId("workflow-canvas-drawer")).toBe(canvas);
    click("版本管理");
    expect(screen.getByLabelText("工作流详情")).toBeInTheDocument();
    click("关闭详情");
    expect(screen.queryByLabelText("工作流详情")).toBeNull();
  });

  it("renders dual-layer dot grid with distinct pattern IDs, rAF pointer highlight, floating focus AI panel, and approval auto-expand", async () => {
    const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");
    const { useWorkspaceStore } = await import("@/lib/store");
    const { act } = await import("@testing-library/react");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/conversation")) return Response.json({ conversation_id: "conv_focus", branch_id: "br_focus" });
      if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) return Response.json(SAMPLE_WORKFLOW);
      return Response.json([]);
    });

    const rafSpy = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 1;
    });

    try {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      render(
        <QueryClientProvider client={client}>
          <ThemeProvider>
            <ModalHostProvider>
              <WorkflowDetailView
                session={SESSION}
                workflowId={SAMPLE_WORKFLOW.workflow_id}
                isPinned={false}
                onTogglePin={vi.fn()}
                onBackToList={vi.fn()}
                onSelectCitation={vi.fn()}
              />
            </ModalHostProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      await screen.findByText("通过自然语言完善此工作流");

      // 1. Dual-layer dot grid with independent pattern IDs and pointer-events: none
      const surface = screen.getByTestId("workflow-canvas-surface");
      const baseGrid = surface.querySelector("svg.workflow-grid-base");
      const highlightGrid = surface.querySelector("svg.workflow-grid-highlight");
      expect(baseGrid).toBeTruthy();
      expect(highlightGrid).toBeTruthy();
      expect((baseGrid as SVGElement).style.pointerEvents).toBe("none");
      expect((highlightGrid as SVGElement).style.pointerEvents).toBe("none");
      const basePatternId = baseGrid?.querySelector("pattern")?.getAttribute("id");
      const highlightPatternId = highlightGrid?.querySelector("pattern")?.getAttribute("id");
      expect(basePatternId).toBeTruthy();
      expect(highlightPatternId).toBeTruthy();
      expect(basePatternId).not.toBe(highlightPatternId);

      // Pointer move updates CSS custom properties ONLY on isolated highlight SVG (never mutating parent surface)
      vi.spyOn(surface, "getBoundingClientRect").mockReturnValue({
        left: 100,
        top: 50,
        width: 800,
        height: 600,
        right: 900,
        bottom: 650,
        x: 100,
        y: 50,
        toJSON: () => ({}),
      });
      const hl = highlightGrid as SVGElement;
      fireEvent(surface, new MouseEvent("pointermove", { bubbles: true, clientX: 245, clientY: 190 }));
      expect(hl.style.getPropertyValue("--wf-pointer-x")).toBe("145px");
      expect(hl.style.getPropertyValue("--wf-pointer-y")).toBe("140px");
      expect(hl.style.getPropertyValue("--wf-pointer-active")).toBe("1");
      expect(surface.style.getPropertyValue("--wf-pointer-x")).toBe("");

      fireEvent(surface, new MouseEvent("pointerleave", { bubbles: false }));
      expect(hl.style.getPropertyValue("--wf-pointer-active")).toBe("0");

      // 2. Typing draft before entering focus mode preserves exact DOM node and text across modes & collapse/expand
      const chatPanel = screen.getByTestId("workflow-chat-panel");
      const textarea = chatPanel.querySelector('textarea[data-slot="prompt-box-input"]') as HTMLTextAreaElement;
      expect(textarea).toBeTruthy();
      fireEvent.change(textarea, { target: { value: "增加一个人工审核节点" } });
      expect(textarea.value).toBe("增加一个人工审核节点");

      fireEvent.click(screen.getByRole("button", { name: "专注画布" }));
      expect(screen.getByTestId("workflow-chat-panel")).toBe(chatPanel);
      expect(chatPanel).toHaveAttribute("data-layout", "floating");
      expect(chatPanel).toHaveAttribute("data-collapsed", "false");
      expect(textarea.value).toBe("增加一个人工审核节点");

      // Minimal Stitch header has no bulky "工作流 AI 助手" heading
      const floatingHeader = screen.getByTestId("workflow-floating-chat-header");
      expect(floatingHeader).not.toHaveTextContent("工作流 AI 助手");

      // Toolbar clears the wider 360px floating panel (360 + 24 = 384px) and matches toggle height
      const toolbar = screen.getByTestId("workflow-canvas-toolbar");
      expect(toolbar.style.left).toBe("384px");

      // Collapse floating panel into top-left icon; toolbar slides to clear 64px toggle
      fireEvent.click(screen.getByTestId("workflow-floating-chat-collapse"));
      expect(chatPanel).toHaveAttribute("data-collapsed", "true");
      expect(screen.getByTestId("workflow-floating-chat-toggle")).toBeInTheDocument();
      expect(toolbar.style.left).toBe("64px");
      expect(textarea.value).toBe("增加一个人工审核节点");

      // 3. Receiving an approval request while collapsed automatically expands the floating panel
      act(() => {
        useWorkspaceStore.getState().beginRun("br_focus", "run_approve_1");
        useWorkspaceStore.getState().patchRun("br_focus", "run_approve_1", () => ({
          activeRunStatus: "WAITING_APPROVAL",
          pendingInteraction: {
            kind: "approval",
            items: [{ index: 0, tool_name: "patch_workflow", args: {}, allowed_decisions: ["approve", "reject"] }],
          },
        }));
      });

      await waitFor(() => {
        expect(chatPanel).toHaveAttribute("data-collapsed", "false");
        expect(screen.queryByTestId("workflow-floating-chat-toggle")).toBeNull();
      });

      // Returning to split mode keeps draft, frosted glass overlay, and offsets canvas toolbar past chat pane
      fireEvent.click(screen.getByRole("button", { name: "退出专注" }));
      expect(screen.getByTestId("workflow-chat-panel")).toBe(chatPanel);
      expect(chatPanel).toHaveAttribute("data-layout", "split");
      expect(chatPanel.className).toContain("backdrop-blur-md");
      expect(chatPanel.querySelector('[data-slot="prompt-box"]')?.className).toContain("backdrop-blur-md");
      expect(toolbar.style.left).toBe("332px");
      expect(textarea.value).toBe("增加一个人工审核节点");

      // Clean up workspace store run state
      act(() => {
        useWorkspaceStore.setState((s) => {
          const next = { ...s.runs };
          delete next.br_focus;
          return { runs: next };
        });
      });
    } finally {
      rafSpy.mockRestore();
    }
  });

  it("renders per-node execution logs inside 执行详情 in WorkflowNodeInspector", async () => {
    const { WorkflowNodeInspector } = await import("@/features/workflows/WorkflowNodeInspector");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");

    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json([]));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const dsl = SAMPLE_WORKFLOW.draft_dsl;
    const llmSpec = dsl.nodes.find((n) => n.id === "analyze")!;

    render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <ModalHostProvider>
            <WorkflowNodeInspector
            session={SESSION}
            workflowId={SAMPLE_WORKFLOW.workflow_id}
            dsl={dsl}
            spec={llmSpec}
            readOnly={false}
            scopedVariables={[]}
            incomingSources={[]}
            nodeIssues={[]}
            selectedRunId="wfr_logs_123456"
            selectedRunNode={{
              node_run_id: "wfn_1",
              workflow_run_id: "wfr_logs_123456",
              node_id: "analyze",
              node_type: "llm",
              attempt: 1,
              status: "COMPLETED",
              inputs: {},
              output_text: "分析完成",
              output_data: {},
              artifact_ids: [],
              agent_run_id: null,
              runtime_thread_id: null,
              pending_interaction: null,
              error_message: null,
              side_effect_committed: false,
              started_at: "2026-12-14T10:00:00.000Z",
              completed_at: "2026-12-14T10:00:01.200Z",
              metrics: {
                duration_ms: 1200,
                model: "gpt-4o-mini",
                usage: { input_tokens: 300, output_tokens: 150, total_tokens: 450 },
              },
              logs: [
                { ts: "2026-12-14T10:00:00.000Z", level: "info", message: "开始执行节点（第 1 轮 · llm）" },
                { ts: "2026-12-14T10:00:00.100Z", level: "info", message: "请求模型 gpt-4o-mini（格式 text）" },
                { ts: "2026-12-14T10:00:01.200Z", level: "success", message: "节点执行完成（耗时 1200ms）" },
              ],
            }}
            onUpdateNode={vi.fn()}
            onCommitDsl={vi.fn()}
            onSelectNode={vi.fn()}
            onCloseDetails={vi.fn()}
            onDeleteNode={vi.fn()}
            onOpenStepPicker={vi.fn()}
            onResumeFailed={vi.fn()}
            onDownloadFile={vi.fn()}
          />
          </ModalHostProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const details = screen.getByTestId("workflow-node-execution-details");
    expect(details).toBeInTheDocument();
    fireEvent.click(details.querySelector("button")!);
    const logsBox = screen.getByTestId("workflow-node-logs");
    expect(logsBox).toHaveTextContent("运行日志");
    expect(logsBox).toHaveTextContent("开始执行节点（第 1 轮 · llm）");
    expect(logsBox).toHaveTextContent("请求模型 gpt-4o-mini（格式 text）");
    expect(logsBox).toHaveTextContent("节点执行完成（耗时 1200ms）");
  });
});
