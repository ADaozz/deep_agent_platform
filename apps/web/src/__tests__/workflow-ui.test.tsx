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
    const navigate = vi.fn();
    const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");
    vi.spyOn(globalThis, "fetch").mockImplementation(async input => {
      const url = String(input);
      if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c", branch_id: "b" });
      if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) return Response.json({
        ...SAMPLE_WORKFLOW, latest_version_num: 4, published_version_num: 2, published_version_id: "v2",
        publication_state: "changed", external_usage: [{
          application_name: "Spring Boot OA", application_id: "app", environment: "prod", version_id: "v1",
          version_num: 1, version_ref: "v1-abcd", run_count: 3, active_count: 1, waiting_count: 1,
          latest_status: "COMPLETED", latest_run_id: "recent", active_run_id: "waiting",
        }],
      });
      return Response.json([]);
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const focus = vi.fn();
    render(
      <QueryClientProvider client={client}>
        <ThemeProvider>
          <ModalHostProvider>
            <WorkflowDetailView session={SESSION} workflowId={SAMPLE_WORKFLOW.workflow_id}
              isPinned={false} onTogglePin={vi.fn()} onBackToList={vi.fn()} onNavigateTab={navigate}
              onSelectCitation={vi.fn()} onFocusChange={focus} />
          </ModalHostProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    // Floating AI panel starts collapsed; expanding reveals empty guide without duplicating workflow summary
    fireEvent.click(await screen.findByTestId("workflow-floating-chat-toggle"));
    await screen.findByText("通过自然语言完善此工作流");
    // Save status & validation summary sit directly beside the workflow title in the header
    const titleStatus = screen.getByTestId("workflow-title-status");
    expect(titleStatus.closest("header")).toBeTruthy();
    const header = titleStatus.closest("header")!;
    expect(header).toHaveTextContent("已发布 v2");
    expect(header).not.toHaveTextContent("已发布 v4");
    const usage = screen.getByRole("button", { name: /Spring Boot OA.*生产环境.*v1/ });
    expect(usage).toHaveTextContent("v1");
    fireEvent.click(usage);
    expect(navigate).toHaveBeenCalledWith("runs", { runId: "waiting", nodeId: null });
    await waitFor(() => {
      expect(titleStatus).toHaveTextContent("已保存");
    });
    const chat = screen.getByTestId("workflow-scroll-fade-mask");
    expect(chat).not.toHaveTextContent(SAMPLE_WORKFLOW.name);
    expect(chat).not.toHaveTextContent(/个节点|无需手动拖拽/);
    const canvas = screen.getByTestId("workflow-canvas-drawer");
    expect(canvas).toBeInTheDocument();
    expect(screen.queryByLabelText("工作流详情")).toBeNull();
    // Unified 4-cluster top toolbar replaces old tabs and more-menu
    expect(screen.queryByTestId("workflow-workspace-tabs")).toBeNull();
    expect(screen.queryByTestId("workflow-more-menu-btn")).toBeNull();
    expect(screen.getByTestId("workflow-top-toolbar").closest("header")).toBeTruthy();
    expect(screen.getByTestId("workflow-debug-toggle-btn")).toHaveTextContent("测试运行");
    expect(screen.getByTestId("workflow-runs-toggle-btn")).toBeInTheDocument();
    expect(screen.getByTestId("workflow-checklist-btn")).toBeInTheDocument();
    expect(screen.getByTestId("workflow-env-vars-btn")).toBeInTheDocument();
    expect(screen.getByTestId("workflow-variables-btn")).toBeInTheDocument();
    expect(screen.getByTestId("workflow-publish-menu-btn")).toHaveTextContent("发布");
    expect(screen.getByTestId("workflow-version-switcher")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "置顶工作流" })).toBeNull();
    // Clicking [x] opens rounded floating 系统变量 drawer cleanly
    fireEvent.click(screen.getByTestId("workflow-variables-btn"));
    const detailDrawer = screen.getByLabelText("工作流详情");
    expect(detailDrawer).toBeInTheDocument();
    expect(detailDrawer.className).toContain("rounded-2xl");
    expect(screen.getByTestId("workflow-state-panel")).toHaveTextContent("系统变量");
    expect(screen.getByTestId("sys-var-user_id")).toBeInTheDocument();
    // Clicking [ENV] opens 环境变量 drawer and side-by-side 添加环境变量 card
    fireEvent.click(screen.getByTestId("workflow-env-vars-btn"));
    expect(screen.getByTestId("workflow-env-vars-panel")).toHaveTextContent("环境变量");
    fireEvent.click(screen.getByTestId("add-env-var-btn"));
    expect(screen.getByTestId("workflow-env-var-editor-card")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("环境变量名"), { target: { value: "API_SECRET" } });
    fireEvent.change(screen.getByLabelText("环境变量值"), { target: { value: "sk-123" } });
    fireEvent.click(screen.getByTestId("env-var-save-btn"));
    expect(screen.getByTestId("env-var-item-API_SECRET")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "关闭详情" }));
    expect(screen.queryByLabelText("工作流详情")).toBeNull();
  });

  it("issues ZERO workflow run list/detail requests in Design mode and supports in-canvas debug, unified runs, API modal, and settings modal", async () => {
    const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");

    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      requestedUrls.push(url);
      if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c_iso", branch_id: "b_iso" });
      if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) return Response.json(SAMPLE_WORKFLOW);
      return Response.json([]);
    });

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

    await screen.findByTestId("workflow-canvas-surface");
    // Give microtasks/effects a tick to confirm zero workflow run list/detail requests fire in default 编排 mode
    await new Promise((r) => setTimeout(r, 80));

    const workflowRunRequests = requestedUrls.filter(
      (u) => u.includes(`/workflows/${SAMPLE_WORKFLOW.workflow_id}/runs`) || u.includes("/workflow-runs/"),
    );
    expect(workflowRunRequests).toEqual([]);
    expect(screen.queryByTestId("workflow-live-execution-banner")).toBeNull();
    expect(screen.queryByTestId("workflow-runtime-interaction-panel")).toBeNull();

    // Old 编排/运行记录 tabs and 更多操作 button are removed; unified 4-cluster toolbar is present
    expect(screen.queryByTestId("workflow-workspace-tabs")).toBeNull();
    expect(screen.queryByTestId("workflow-more-menu-btn")).toBeNull();
    expect(screen.getByTestId("workflow-top-toolbar")).toBeInTheDocument();

    // Clicking 测试运行 opens the right-side debug drawer INSIDE the full React Flow canvas (no page switch!)
    fireEvent.click(screen.getByTestId("workflow-debug-toggle-btn"));
    await screen.findByTestId("workflow-debug-drawer");
    expect(screen.getByTestId("workflow-canvas-surface")).toBeInTheDocument();
    expect(screen.getByTestId("debug-start-run-btn")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("debug-drawer-close"));
    expect(screen.queryByTestId("workflow-debug-drawer")).toBeNull();

    // Opening API modal via Publish dropdown -> API 接入与密钥
    fireEvent.click(screen.getByTestId("workflow-publish-menu-btn"));
    fireEvent.click(await screen.findByTestId("workflow-api-integration-btn"));
    await screen.findByTestId("workflow-api-modal");
    fireEvent.click(screen.getByTestId("workflow-api-modal-close"));
    expect(screen.queryByTestId("workflow-api-modal")).toBeNull();

    // Opening Settings modal via Publish dropdown -> 环境与定时设置
    fireEvent.click(screen.getByTestId("workflow-publish-menu-btn"));
    fireEvent.click(await screen.findByTestId("workflow-open-settings-btn"));
    await screen.findByTestId("workflow-settings-modal");
    expect(screen.getByTestId("settings-env-connectors")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("workflow-settings-modal-close"));
    expect(screen.queryByTestId("workflow-settings-modal")).toBeNull();

    // Clicking Run History icon opens 运行历史 popover first, then 查看全部运行记录 opens unified runs view
    fireEvent.click(screen.getByTestId("workflow-runs-toggle-btn"));
    await screen.findByTestId("workflow-runs-popover");
    fireEvent.click(screen.getByTestId("workflow-runs-view-all-btn"));
    await screen.findByTestId("workflow-runs-tab");
    expect(screen.getByTestId("runs-scope-prod")).toBeInTheDocument();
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

      // Wait for canvas surface to mount (floating AI panel starts collapsed by default)
      await screen.findByTestId("workflow-canvas-surface");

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

      // 2. Unified collapsible floating AI panel starts collapsed (non-permanent) in normal mode,
      //    shares dark toggle background with toolbar, and uses one single style across normal & focus modes
      const chatPanel = screen.getByTestId("workflow-chat-panel");
      expect(chatPanel).toHaveAttribute("data-layout", "floating");
      expect(chatPanel).toHaveAttribute("data-collapsed", "true");
      const toggleBtn = screen.getByTestId("workflow-floating-chat-toggle");
      expect(toggleBtn.className).toContain("bg-background/95");
      expect(toggleBtn.className).toContain("border-border/70");
      const toolbar = screen.getByTestId("workflow-canvas-toolbar");
      expect(toolbar.style.left).toBe("64px");

      // React Flow attribution link is hidden cleanly
      expect(screen.queryByLabelText("React Flow attribution")).toBeNull();

      // Expand floating panel, type draft, verify frosted glass on outer panel & no nested blur
      fireEvent.click(toggleBtn);
      expect(chatPanel).toHaveAttribute("data-collapsed", "false");
      expect(toolbar.style.left).toBe("384px");
      const textarea = chatPanel.querySelector('textarea[data-slot="prompt-box-input"]') as HTMLTextAreaElement;
      expect(textarea).toBeTruthy();
      fireEvent.change(textarea, { target: { value: "增加一个人工审核节点" } });
      expect(textarea.value).toBe("增加一个人工审核节点");

      // Minimal Stitch header has no bulky "工作流 AI 助手" heading
      const floatingHeader = screen.getByTestId("workflow-floating-chat-header");
      expect(floatingHeader).not.toHaveTextContent("工作流 AI 助手");

      // Collapse floating panel into top-left icon; toolbar slides to clear 64px toggle
      fireEvent.click(screen.getByTestId("workflow-floating-chat-collapse"));
      expect(chatPanel).toHaveAttribute("data-collapsed", "true");
      expect(screen.getByTestId("workflow-floating-chat-toggle")).toBeInTheDocument();
      expect(toolbar.style.left).toBe("64px");
      expect(textarea.value).toBe("增加一个人工审核节点");

      // 3. Receiving a human input request while collapsed automatically expands the floating panel
      act(() => {
        useWorkspaceStore.getState().beginRun("br_focus", "run_input_1");
        useWorkspaceStore.getState().patchRun("br_focus", "run_input_1", () => ({
          activeRunStatus: "WAITING_INPUT",
          pendingInteraction: {
            kind: "human_input",
            prompt: { title: "补充执行参数", fields: [{ id: "target", label: "目标", type: "text" }] },
          },
        }));
      });

      await waitFor(() => {
        expect(chatPanel).toHaveAttribute("data-collapsed", "false");
        expect(screen.queryByTestId("workflow-floating-chat-toggle")).toBeNull();
      });

      // Expanded floating panel keeps frosted glass on outer container without nested backdrop-blur flicker on inner composer
      expect(screen.getByTestId("workflow-chat-panel")).toBe(chatPanel);
      expect(chatPanel).toHaveAttribute("data-layout", "floating");
      expect(chatPanel.className).toContain("backdrop-blur-md");
      expect(chatPanel.querySelector('[data-slot="prompt-box"]')?.className).not.toContain("backdrop-blur");
      expect(toolbar.style.left).toBe("384px");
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

    // Exactly 2 unified underline tabs appear on every node: 设置 / 上次运行
    const tabs = screen.getByTestId("workflow-inspector-tabs").querySelectorAll('[role="tab"]');
    expect(tabs).toHaveLength(2);
    expect(screen.getByTestId("workflow-inspector-tab-basic")).toHaveTextContent("设置");
    expect(screen.getByTestId("workflow-inspector-tab-execution")).toHaveTextContent("上次运行");
    expect(screen.queryByTestId("workflow-inspector-tab-advanced")).toBeNull();
    expect(screen.getByLabelText("节点描述")).toBeInTheDocument();

    // Collapsible 高级设置 stays inside 设置 tab without cluttering top tabs
    fireEvent.click(screen.getByTestId("workflow-inspector-advanced-toggle"));
    expect(screen.getByTestId("workflow-inspector-advanced-panel")).toBeInTheDocument();

    // Switching to 上次运行 directly renders telemetry and run logs without duplicate 执行耗时 card
    fireEvent.click(screen.getByTestId("workflow-inspector-tab-execution"));
    const details = screen.getByTestId("workflow-node-execution-details");
    expect(details).toBeInTheDocument();
    expect(details).not.toHaveTextContent("执行耗时");
    const logsBox = screen.getByTestId("workflow-node-logs");
    expect(logsBox).toHaveTextContent("运行日志");
    expect(logsBox).toHaveTextContent("开始执行节点（第 1 轮 · llm）");
    expect(logsBox).toHaveTextContent("请求模型 gpt-4o-mini（格式 text）");
    expect(logsBox).toHaveTextContent("节点执行完成（耗时 1200ms）");
  });

  it("renders PythonCodeEditor with syntax highlighting, line numbers, and .py import", async () => {
    const { PythonCodeEditor } = await import("@/features/workflows/PythonCodeEditor");
    const onChange = vi.fn();
    render(
      <PythonCodeEditor
        value={`def main(inputs, nodes, state):\n    # check\n    return {"ok": True}`}
        onChange={onChange}
      />,
    );

    expect(screen.getByTestId("python-code-line-numbers")).toHaveTextContent("123");
    expect(screen.getByTestId("python-code-highlight").querySelector("span")).toBeTruthy();

    const fileInput = screen.getByTestId("code-import-py-input") as HTMLInputElement;
    const pyFile = new File(['def main(inputs, nodes, state):\n    return {"imported": 1}\n'], "rule.py", {
      type: "text/x-python",
    });
    fireEvent.change(fileInput, { target: { files: [pyFile] } });
    await waitFor(() => {
      expect(onChange).toHaveBeenCalledWith('def main(inputs, nodes, state):\n    return {"imported": 1}\n');
    });
  });

  it("computes adaptive node focus centered in the effective unobstructed area and capped at 1.2x zoom", async () => {
    const {
      ADAPTIVE_FOCUS_MAX_ZOOM,
      computeAdaptiveNodeFocusViewport,
    } = await import("@/features/workflows/WorkflowViewport");

    const node = { x: 400, y: 200, width: 264, height: 140 };

    // 1. Spacious canvas (AI panel collapsed, leftInset=0): zoom caps cleanly at 1.2x and centers in container
    const collapsed = computeAdaptiveNodeFocusViewport(node, 1100, 740, { left: 0, right: 0 });
    expect(collapsed.zoom).toBe(ADAPTIVE_FOCUS_MAX_ZOOM);
    const collapsedNodeCenterX = (node.x + node.width / 2) * collapsed.zoom + collapsed.x;
    expect(Math.abs(collapsedNodeCenterX - 550)).toBeLessThanOrEqual(1);

    // 2. AI panel expanded (leftInset=384): effective area shrinks -> zoom scales down & re-centers inside [384..1100]
    const expanded = computeAdaptiveNodeFocusViewport(node, 1100, 740, { left: 384, right: 0 });
    expect(expanded.zoom).toBeLessThan(collapsed.zoom);
    expect(expanded.zoom).toBeGreaterThanOrEqual(0.4);
    const expandedNodeCenterX = (node.x + node.width / 2) * expanded.zoom + expanded.x;
    expect(Math.abs(expandedNodeCenterX - (384 + (1100 - 384) / 2))).toBeLessThanOrEqual(1);

    // 3. Narrower canvas with overlapping right inspector (leftInset=384, rightInset=340): still fits node without clipping
    const tight = computeAdaptiveNodeFocusViewport(node, 1000, 680, { left: 384, right: 340 });
    expect(tight.zoom).toBeLessThan(expanded.zoom);
    const tightLeft = node.x * tight.zoom + tight.x;
    const tightRight = (node.x + node.width) * tight.zoom + tight.x;
    expect(tightLeft).toBeGreaterThanOrEqual(384);
    expect(tightRight).toBeLessThanOrEqual(1000 - 340);

    // 4. Ultrawide monitor never exceeds 1.2x auto-focus cap
    const ultrawide = computeAdaptiveNodeFocusViewport(node, 2560, 1440, { left: 0, right: 0 });
    expect(ultrawide.zoom).toBe(ADAPTIVE_FOCUS_MAX_ZOOM);
  });

  it("classifies workflow edges into main trunk, secondary branch, fallback, and loop-back roles", async () => {
    const { buildWorkflowGraph, computeEdgePathRoles } = await import("@/features/workflows/workflowGraph");
    const dsl = {
      schema_version: "1.0",
      name: "trunk-classification",
      nodes: [
        { id: "inp", type: "input" as const, title: "输入" },
        { id: "parse", type: "file_parse" as const, title: "解析" },
        {
          id: "gate",
          type: "condition" as const,
          title: "规则校验",
          cases: [
            { id: "case_ok", label: "校验通过", expression: "nodes.parse.valid == true" },
            { id: "case_fix", label: "需要修复", expression: "nodes.parse.valid == false" },
          ],
        },
        { id: "compile", type: "code" as const, title: "编译 HTML" },
        { id: "fix", type: "llm" as const, title: "定向修复" },
        { id: "out", type: "output" as const, title: "输出" },
      ],
      edges: [
        { source: "inp", target: "parse" }, // 0: trunk
        { source: "parse", target: "gate" }, // 1: trunk
        { source: "gate", target: "compile", condition_label: "case_ok" }, // 2: trunk
        { source: "compile", target: "out" }, // 3: trunk
        { source: "gate", target: "fix", condition_label: "case_fix" }, // 4: fallback
        { source: "fix", target: "gate", edge_kind: "loop_back" as const, max_iterations: 3 }, // 5: loop_back
      ],
    };
    const graph = buildWorkflowGraph(dsl);
    const roles = computeEdgePathRoles(dsl, graph);
    expect(roles.get(0)).toBe("trunk");
    expect(roles.get(1)).toBe("trunk");
    expect(roles.get(2)).toBe("trunk");
    expect(roles.get(3)).toBe("trunk");
    expect(roles.get(4)).toBe("fallback");
    expect(roles.get(5)).toBe("loop_back");
  });

  it("places version switcher left of publish, supports inline version renaming, and switches snapshots", async () => {
    const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");

    let currentVersions = [
      {
        version_id: "wfv_2",
        workflow_id: SAMPLE_WORKFLOW.workflow_id,
        version_num: 2,
        name: "",
        dsl: SAMPLE_WORKFLOW.draft_dsl,
        dsl_hash: "h2",
        created_by: "u1",
        created_at: "2026-12-16T04:00:00Z",
      },
      {
        version_id: "wfv_1",
        workflow_id: SAMPLE_WORKFLOW.workflow_id,
        version_num: 1,
        name: "初始基线",
        dsl: SAMPLE_WORKFLOW.draft_dsl,
        dsl_hash: "h1",
        created_by: "u1",
        created_at: "2026-12-15T04:00:00Z",
      },
    ];
    let renamePayload: { name?: string } | null = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c", branch_id: "b" });
      if (url.includes("/versions/wfv_2") && method === "PATCH") {
        renamePayload = JSON.parse(String(init?.body ?? "{}"));
        currentVersions = currentVersions.map((v) =>
          v.version_id === "wfv_2" ? { ...v, name: renamePayload?.name ?? "" } : v,
        );
        return Response.json(currentVersions[0]);
      }
      if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) {
        return Response.json({
          ...SAMPLE_WORKFLOW,
          latest_version_num: 2,
          published_version_id: "wfv_2",
          versions: currentVersions,
        });
      }
      return Response.json([]);
    });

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

    const switcher = await screen.findByTestId("workflow-version-switcher");
    const publishBtn = screen.getByTestId("workflow-publish-menu-btn");
    // Version switcher icon sits right of Publish button in the unified 4-cluster toolbar
    expect(publishBtn.compareDocumentPosition(switcher) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByTestId("workflow-detail-version-badge")).toBeNull();

    // Open dropdown, rename v2 inline, verify PATCH and updated label
    fireEvent.click(switcher);
    const menu = await screen.findByTestId("workflow-version-menu");
    expect(menu).toHaveTextContent("当前草稿");
    expect(menu).toHaveTextContent("初始基线");

    fireEvent.click(screen.getByTestId("rename-version-btn-wfv_2"));
    const input = await screen.findByTestId("version-name-input-wfv_2");
    fireEvent.change(input, { target: { value: "生产稳定版" } });
    fireEvent.click(screen.getByTestId("save-version-name-wfv_2"));

    await waitFor(() => expect(renamePayload).toEqual({ name: "生产稳定版" }));
    await waitFor(() => expect(screen.getByTestId("workflow-version-menu")).toHaveTextContent("生产稳定版"));

    // Empty guide omits removed schedule chip before switching to snapshot
    const emptyGuide = await screen.findByTestId("workflow-empty-guide");
    expect(emptyGuide.textContent).not.toContain("每周五 17:00 定时运行");

    // Select v1 snapshot -> shows read-only preview banner & locks AI panel -> return to draft
    fireEvent.click(screen.getByText("初始基线"));
    await screen.findByTestId("workflow-version-preview-banner");
    expect(screen.getByTestId("workflow-version-switcher")).toHaveAttribute(
      "title",
      expect.stringContaining("v1 · 初始基线"),
    );
    expect(screen.getByTestId("workflow-ai-readonly-notice")).toHaveTextContent("只读快照，AI 不可修改");
    expect(screen.getByTestId("workflow-ai-readonly-empty")).toHaveTextContent("v1 只读快照");
    expect(screen.queryByTestId("workflow-empty-guide")).toBeNull();
    fireEvent.click(screen.getByTestId("workflow-back-to-draft-btn"));
    expect(screen.queryByTestId("workflow-version-preview-banner")).toBeNull();
    expect(screen.queryByTestId("workflow-ai-readonly-notice")).toBeNull();
    expect(await screen.findByTestId("workflow-empty-guide")).toBeInTheDocument();
  });

  it("auto-generates business form for in-canvas debug, unifies runs timeline, and picks connectors by name in settings", async () => {
    const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");

    const wfWithTypedInputs = {
      ...SAMPLE_WORKFLOW,
      environment_configs: {
        prod: { connector_bindings: { "slot:oa_writeback": "ins_oa_prod" } },
        test: { connector_bindings: {} },
        debug: { connector_bindings: {} },
      },
      draft_dsl: {
        ...SAMPLE_WORKFLOW.draft_dsl,
        inputs: {
          title: { type: "string" as const, description: "采购单标题", required: true, default: "采购测试单" },
          amount: { type: "number" as const, description: "申请金额", required: true, default: 65000 },
        },
        nodes: [
          ...SAMPLE_WORKFLOW.draft_dsl.nodes,
          { id: "oa_cb", type: "tool" as const, title: "回写 OA 审批结果", connector_id: "slot:oa_writeback", tool_name: "oa_callback" },
        ],
      },
    };

    const captured: { debugRunPayload: Record<string, unknown> | null } = { debugRunPayload: null };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c_r2", branch_id: "b_r2" });
      if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) return Response.json(wfWithTypedInputs);
      if (url.includes("/connectors/installations")) {
        return Response.json([
          {
            installation: { installation_id: "ins_oa_test", definition_id: "def_1", scope: "organization", enabled: true, revoked_at: null, cached_tools: [] },
            definition: { definition_id: "def_1", slug: "oa-test", display_name: "OA 测试连接器", transport: "http_api", auth_type: "bearer", enabled: true },
            my_connection: null,
          },
          {
            installation: { installation_id: "ins_oa_prod", definition_id: "def_2", scope: "organization", enabled: true, revoked_at: null, cached_tools: [] },
            definition: { definition_id: "def_2", slug: "oa-prod", display_name: "OA 生产连接器", transport: "http_api", auth_type: "bearer", enabled: true },
            my_connection: null,
          },
        ]);
      }
      if (url.includes(`/workflows/${SAMPLE_WORKFLOW.workflow_id}/runs`) && method === "POST") {
        captured.debugRunPayload = JSON.parse(String(init?.body ?? "{}"));
        return Response.json({
          workflow_run_id: "wfr_debug_r2",
          workflow_id: SAMPLE_WORKFLOW.workflow_id,
          environment: "debug",
          trigger_type: "test",
          status: "COMPLETED",
          inputs: (captured.debugRunPayload?.inputs as Record<string, unknown>) ?? {},
          outputs: { ok: true },
          created_at: "2026-12-29T05:00:00Z",
          nodes: [
            {
              node_run_id: "nr_1",
              workflow_run_id: "wfr_debug_r2",
              node_id: "in",
              node_type: "input",
              attempt: 1,
              status: "COMPLETED",
              inputs: {},
              output_text: "采购测试单",
              output_data: { title: "采购测试单", amount: 65000 },
              artifact_ids: [],
              started_at: "2026-12-29T05:00:00Z",
              completed_at: "2026-12-29T05:00:01Z",
              metrics: { duration_ms: 12 },
              logs: [],
            },
          ],
        });
      }
      if (url.includes(`/workflows/${SAMPLE_WORKFLOW.workflow_id}/runs`) && method === "GET") {
        return Response.json([
          {
            workflow_run_id: "wfr_prod_1",
            workflow_id: SAMPLE_WORKFLOW.workflow_id,
            environment: "prod",
            trigger_type: "api",
            business_key: "OA-PO-65000",
            status: "COMPLETED",
            created_at: "2026-12-29T04:00:00Z",
            nodes: [],
          },
          {
            workflow_run_id: "wfr_test_1",
            workflow_id: SAMPLE_WORKFLOW.workflow_id,
            environment: "test",
            trigger_type: "api",
            business_key: "OA-TEST-999",
            status: "COMPLETED",
            created_at: "2026-12-29T04:05:00Z",
            nodes: [],
          },
        ]);
      }
      if (url.endsWith("/workflow-runs/wfr_prod_1")) {
        return Response.json({
          workflow_run_id: "wfr_prod_1",
          workflow_id: SAMPLE_WORKFLOW.workflow_id,
          environment: "prod",
          trigger_type: "api",
          business_key: "OA-PO-65000",
          status: "COMPLETED",
          revision: 3,
          dsl_snapshot: wfWithTypedInputs.draft_dsl,
          created_at: "2026-12-29T04:00:00Z",
          nodes: [
            {
              node_run_id: "nr_p1",
              workflow_run_id: "wfr_prod_1",
              node_id: "in",
              node_type: "input",
              attempt: 1,
              status: "COMPLETED",
              inputs: {},
              output_text: "OA-PO-65000",
              output_data: {},
              artifact_ids: [],
              started_at: "2026-12-29T04:00:00Z",
              completed_at: "2026-12-29T04:00:01Z",
              metrics: { duration_ms: 8 },
              logs: [],
            },
          ],
        });
      }
      if (url.endsWith("/approvals")) return Response.json([]);
      return Response.json([]);
    });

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

    await screen.findByTestId("workflow-canvas-surface");

    // 1. Open in-canvas debug drawer -> auto-generated business form works without writing JSON
    fireEvent.click(screen.getByTestId("workflow-debug-toggle-btn"));
    const form = await screen.findByTestId("debug-business-form");
    expect(form).toHaveTextContent("采购单标题");
    expect(form).toHaveTextContent("申请金额");
    fireEvent.click(screen.getByTestId("debug-start-run-btn"));
    await waitFor(() => expect(captured.debugRunPayload?.environment).toBe("debug"));
    expect((captured.debugRunPayload?.inputs as Record<string, unknown>)?.amount).toBe(65000);
    await screen.findByTestId("debug-execution-result");
    fireEvent.click(screen.getByTestId("debug-drawer-close"));

    // 2. Settings modal opens via Publish dropdown -> 环境与定时设置 and lists human-readable connector names
    fireEvent.click(screen.getByTestId("workflow-publish-menu-btn"));
    fireEvent.click(await screen.findByTestId("workflow-open-settings-btn"));
    const envSection = await screen.findByTestId("settings-env-connectors");
    expect(envSection).toHaveTextContent("回写 OA 审批结果");
    expect(envSection).toHaveTextContent("测试环境未配置（不回退生产）");
    expect(envSection).not.toHaveTextContent("逻辑槽位名");
    fireEvent.click(screen.getByTestId("workflow-settings-modal-close"));

    // 3. Clicking Run History icon opens 运行历史 popover showing recent runs; 查看全部运行记录 opens unified timeline
    fireEvent.click(screen.getByTestId("workflow-runs-toggle-btn"));
    await screen.findByTestId("workflow-runs-popover");
    await screen.findByTestId("runs-popover-item-wfr_prod_1");
    fireEvent.click(screen.getByTestId("workflow-runs-view-all-btn"));
    await screen.findByTestId("runs-row-wfr_prod_1");
    expect(screen.queryByTestId("runs-row-wfr_test_1")).toBeNull();
    fireEvent.click(screen.getByTestId("runs-row-wfr_prod_1"));
    await screen.findByTestId("runs-unified-timeline");
    expect(screen.queryByTestId("runs-tech-info-panel")).toBeNull();
    expect(screen.queryByTestId("runs-topology-modal")).toBeNull();
    fireEvent.click(screen.getByTestId("runs-tech-info-toggle"));
    expect(screen.getByTestId("runs-tech-info-panel")).toHaveTextContent("wfr_prod_1");
    fireEvent.click(screen.getByTestId("runs-view-topology-btn"));
    await screen.findByTestId("runs-topology-modal");
    fireEvent.click(screen.getByTestId("runs-topology-modal-close"));
  });

  it("attaches picked node to cursor before dropping on canvas click, and cancels on Escape", async () => {
    const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
    const { ModalHostProvider } = await import("@/components/modal/ModalHost");
    const { ThemeProvider } = await import("@/lib/theme");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c_pl", branch_id: "b_pl" });
      if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) return Response.json(SAMPLE_WORKFLOW);
      return Response.json([]);
    });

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

    await screen.findByTestId("workflow-canvas-surface");

    // 1. Pick 条件分支 from 添加节点 -> attaches ghost to cursor, does NOT immediately open inspector/add node
    fireEvent.click(screen.getByTestId("workflow-add-node-btn"));
    const condItem = await screen.findByTestId("workflow-add-step-condition");
    fireEvent.click(condItem, { clientX: 320, clientY: 220 });

    expect(screen.getByTestId("workflow-placement-overlay")).toBeInTheDocument();
    expect(screen.getByTestId("workflow-placement-ghost")).toBeInTheDocument();
    expect(screen.queryByTestId("workflow-node-inspector")).toBeNull();

    // 2. Escape cancels placement cleanly without adding node
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("workflow-placement-overlay")).toBeNull();
    expect(screen.queryByTestId("workflow-node-inspector")).toBeNull();

    // 3. Pick 条件分支 again -> click on canvas overlay -> drops node and opens 2-tab inspector with IF/ELIF/ELSE
    fireEvent.click(screen.getByTestId("workflow-add-node-btn"));
    fireEvent.click(await screen.findByTestId("workflow-add-step-condition"), { clientX: 340, clientY: 240 });
    const overlay = screen.getByTestId("workflow-placement-overlay");
    fireEvent.click(overlay, { clientX: 520, clientY: 300 });

    expect(screen.queryByTestId("workflow-placement-overlay")).toBeNull();
    const inspector = await screen.findByTestId("workflow-node-inspector");
    expect(inspector).toBeInTheDocument();
    expect(screen.getByTestId("workflow-inspector-tab-basic")).toHaveTextContent("设置");
    expect(screen.getByTestId("workflow-inspector-tab-execution")).toHaveTextContent("上次运行");
    expect(screen.getByTestId("workflow-condition-builder")).toBeInTheDocument();
    expect(screen.getByTestId("workflow-add-elif-btn")).toHaveTextContent("ELIF");
  });
});

it("does not reuse the previous principal's card, history, or schedules in the same tenant", async () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const renderCard = (session: AuthSession) => (
    <QueryClientProvider client={queryClient}>
      <WorkflowCard session={session} workflowId={SAMPLE_WORKFLOW.workflow_id} onOpenCanvas={vi.fn()} />
    </QueryClientProvider>
  );
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    Response.json(String(input).endsWith("/workflows/" + SAMPLE_WORKFLOW.workflow_id) ? SAMPLE_WORKFLOW : []));
  const { rerender } = render(renderCard(SESSION));
  await screen.findByText(SAMPLE_WORKFLOW.name);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
  fetch.mockImplementation(async () => new Response("{}", { status: 404 }));
  rerender(renderCard({ ...SESSION, principalId: "someone-else", token: "other" }));
  expect(screen.queryByText(SAMPLE_WORKFLOW.name)).toBeNull();
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
  expect(screen.queryByText(SAMPLE_WORKFLOW.name)).toBeNull();
});

it("locks both canvas and AI assistant when workflow has can_edit=false", async () => {
  const { WorkflowDetailView } = await import("@/features/workflows/WorkflowDetailView");
  const { ModalHostProvider } = await import("@/components/modal/ModalHost");
  const { ThemeProvider } = await import("@/lib/theme");

  const readOnlyWf = {
    ...SAMPLE_WORKFLOW,
    visibility: "tenant" as const,
    can_edit: false,
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c_ro", branch_id: "b_ro" });
    if (url.endsWith(SAMPLE_WORKFLOW.workflow_id)) return Response.json(readOnlyWf);
    if (url.includes("/messages")) return Response.json([]);
    if (url.includes("/runs")) return Response.json([]);
    return Response.json([]);
  });

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <ThemeProvider>
      <QueryClientProvider client={qc}>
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
      </QueryClientProvider>
    </ThemeProvider>,
  );

  expect(await screen.findByTestId("workflow-canvas-readonly-pill")).toHaveTextContent("只读权限");
  expect(screen.getByTestId("workflow-ai-readonly-notice")).toHaveTextContent("当前工作流为只读权限，AI 不可修改");
  expect(screen.queryByTestId("workflow-empty-guide")).toBeNull();
});
