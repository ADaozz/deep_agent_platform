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
      { id: "analyze", type: "agent", title: "整理风险" },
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
