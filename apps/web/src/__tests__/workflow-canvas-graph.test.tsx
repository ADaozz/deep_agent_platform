import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { WorkflowCanvasDrawer } from "@/features/workflows/WorkflowCanvasDrawer";
import { parseConditionExpression, serializeConditionRules } from "@/features/workflows/WorkflowNodeInspector";
import type { AuthSession, WorkflowDSL, WorkflowItem } from "@/lib/api";
import { ThemeProvider } from "@/lib/theme";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "u@example.com",
  displayName: "Alice",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

function makeWorkflow(dsl: WorkflowDSL): WorkflowItem {
  return {
    workflow_id: "wf_graph_test_000001",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    project_id: null,
    owner_principal_id: "usr_1",
    visibility: "personal",
    name: dsl.name,
    description: "画布与变量范围集成测试",
    draft_dsl: dsl,
    latest_version_num: 1,
    published_version_id: null,
    source_conversation_id: null,
    source_branch_id: null,
    archived: false,
    created_at: "2026-12-14T00:00:00Z",
    updated_at: "2026-12-14T00:00:00Z",
  };
}

function mockWorkflowApi(initialWorkflow: WorkflowItem) {
  let current = initialWorkflow;
  const savedDsls: WorkflowDSL[] = [];

  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (url.endsWith(`/workflows/${current.workflow_id}`) && method === "GET") {
      return Response.json(current);
    }
    if (url.endsWith(`/workflows/${current.workflow_id}/draft`) && method === "PUT") {
      const body = JSON.parse(String(init?.body ?? "{}")) as { dsl?: WorkflowDSL };
      if (body.dsl) {
        savedDsls.push(body.dsl);
        current = { ...current, draft_dsl: body.dsl };
      }
      return Response.json(current);
    }
    return Response.json([]);
  });

  return { savedDsls };
}

function renderCanvas(workflow: WorkflowItem) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ThemeProvider>
        <ModalHostProvider>
          <WorkflowCanvasDrawer
            session={SESSION}
            workflowId={workflow.workflow_id}
            embedded
            onClose={vi.fn()}
          />
        </ModalHostProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("WorkflowCanvasDrawer branching, convergence & scoped variables", () => {
  it("scopes upstream variables per parallel branch and exposes both branches after convergence", async () => {
    const dsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "并行分叉与汇合测试",
      inputs: {
        period: { type: "string", description: "统计周期", required: true },
      },
      nodes: [
        { id: "start", type: "input", title: "输入", position: { x: 40, y: 120 } },
        { id: "a", type: "llm", title: "左侧分析", instruction: "", position: { x: 320, y: 40 } },
        { id: "b", type: "knowledge", title: "右侧检索", query: "", position: { x: 320, y: 200 } },
        { id: "out", type: "output", title: "汇总输出", instruction: "", position: { x: 640, y: 120 } },
      ],
      edges: [
        { source: "start", target: "a" },
        { source: "start", target: "b" },
        { source: "a", target: "out" },
        { source: "b", target: "out" },
      ],
    };

    const { savedDsls } = mockWorkflowApi(makeWorkflow(dsl));
    renderCanvas(makeWorkflow(dsl));

    // Wait for nodes to render on canvas and select parallel branch B
    const nodeB = await screen.findByTestId("wf-node-b");
    fireEvent.click(nodeB);

    // Inspector opens for branch B; convergence panel must NOT appear (only 1 incoming branch)
    const detailPanel = await screen.findByLabelText("工作流详情");
    expect(screen.queryByTestId("workflow-convergence-panel")).toBeNull();

    // Open variable picker on branch B's query field
    fireEvent.click(screen.getByRole("button", { name: "插入变量" }));
    expect(screen.getByTitle("inputs.period")).toBeInTheDocument();
    // Sibling branch A MUST NOT be selectable from branch B
    expect(screen.queryByTitle("nodes.a.output")).toBeNull();
    expect(detailPanel).not.toHaveTextContent("左侧分析");
    // Downstream node MUST NOT be selectable from branch B
    expect(screen.queryByTitle("nodes.out.output")).toBeNull();
    expect(detailPanel).not.toHaveTextContent("汇总输出");

    // Close picker and select converged node `out`
    fireEvent.click(screen.getByRole("button", { name: "插入变量" }));
    fireEvent.click(screen.getByTestId("wf-node-out"));

    // Converged node shows convergence panel with both incoming branches
    const convergencePanel = await screen.findByTestId("workflow-convergence-panel");
    expect(convergencePanel).toHaveTextContent("已汇合 2 条上游分支");
    expect(convergencePanel).toHaveTextContent("左侧分析");
    expect(convergencePanel).toHaveTextContent("右侧检索");

    // Open variable picker on converged node `out`: BOTH branches + inputs must be visible
    fireEvent.click(screen.getByRole("button", { name: "插入变量" }));
    expect(screen.getByTitle("inputs.period")).toBeInTheDocument();
    expect(screen.getByTitle("nodes.a.output")).toBeInTheDocument();
    expect(screen.getByTitle("nodes.b.count")).toBeInTheDocument();
    expect(screen.getByTitle("nodes.b.output")).toBeInTheDocument();

    // Clicking a variable inserts {{nodes.a.output}} into out's instruction
    fireEvent.click(screen.getByTitle("nodes.a.output"));
    const instructionTextarea = screen.getByLabelText("任务说明");
    expect(instructionTextarea).toHaveValue("{{nodes.a.output}}");

    // Clicking "按来源分组汇总" inserts an explicit merge node between [a, b] and out
    fireEvent.click(screen.getByRole("button", { name: "按来源分组汇总" }));
    await waitFor(() => {
      const latest = savedDsls.at(-1);
      expect(latest).toBeDefined();
      const mergeNode = latest?.nodes.find((n) => n.type === "merge");
      expect(mergeNode).toBeDefined();
      expect(latest?.edges).toEqual(
        expect.arrayContaining([
          expect.objectContaining({ source: "a", target: mergeNode?.id }),
          expect.objectContaining({ source: "b", target: mergeNode?.id }),
          expect.objectContaining({ source: mergeNode?.id, target: "out" }),
        ]),
      );
    });
  });

  it("supports condition true/false branch quick-add and excludes duplicate input / synthetic types from picker", async () => {
    const dsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "条件分支测试",
      inputs: {
        score: { type: "number", description: "评分" },
      },
      nodes: [
        { id: "start", type: "input", title: "输入", position: { x: 40, y: 120 } },
        { id: "cond", type: "condition", title: "是否达标", expression: "", position: { x: 300, y: 120 } },
        { id: "yesNode", type: "llm", title: "发送通知", position: { x: 600, y: 40 } },
        { id: "noNode", type: "llm", title: "重试处理", position: { x: 600, y: 200 } },
      ],
      edges: [
        { source: "start", target: "cond" },
        { source: "cond", target: "yesNode", condition_label: "true" },
        { source: "cond", target: "noNode", condition_label: "false" },
      ],
    };

    const { savedDsls } = mockWorkflowApi(makeWorkflow(dsl));
    renderCanvas(makeWorkflow(dsl));

    await screen.findByTestId("wf-node-cond");

    // Hovering "添加节点" expands the step picker without requiring a click
    expect(screen.queryByTestId("workflow-step-picker")).toBeNull();
    fireEvent.mouseEnter(screen.getByRole("button", { name: /添加节点/ }));
    expect(screen.getByTestId("workflow-step-picker")).toBeInTheDocument();

    // Condition node renders quick-add buttons for both "满足" and "否则" branches
    const trueBranchBtn = screen.getByLabelText("在 是否达标 满足分支添加步骤");
    expect(screen.getByLabelText("在 是否达标 否则分支添加步骤")).toBeInTheDocument();

    // Open step picker on the "满足" branch
    fireEvent.click(trueBranchBtn);
    expect(screen.getByText("从「是否达标」（满足）添加下游步骤")).toBeInTheDocument();

    // Picker excludes duplicate "输入", synthetic "并行", and "汇总"
    expect(screen.queryByRole("button", { name: /^输入/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^并行/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^汇总/ })).toBeNull();

    // Add a tool step on the "满足" branch
    fireEvent.click(screen.getByRole("button", { name: /^工具/ }));

    await waitFor(() => {
      const latest = savedDsls.at(-1);
      expect(latest).toBeDefined();
      const addedTool = latest?.nodes.find((n) => n.type === "tool");
      expect(addedTool).toBeDefined();
      expect(latest?.edges).toEqual(
        expect.arrayContaining([
          expect.objectContaining({
            source: "cond",
            target: addedTool?.id,
            condition_label: "true",
          }),
          expect.objectContaining({
            source: "cond",
            target: "noNode",
            condition_label: "false",
          }),
        ]),
      );
    });
  });

  it("shows missing-config alert icon on nodes, displays Chinese required hints in inspector, and clears when filled", async () => {
    const dsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "节点校验提醒测试",
      inputs: {
        topic: { type: "string", description: "主题" },
      },
      nodes: [
        { id: "start", type: "input", title: "输入", position: { x: 40, y: 120 } },
        { id: "llm1", type: "llm", title: "内容撰写", instruction: "", position: { x: 320, y: 120 } },
      ],
      edges: [{ source: "start", target: "llm1" }],
    };

    const wf: WorkflowItem = {
      ...makeWorkflow(dsl),
      validation: {
        valid: false,
        issues: [
          {
            code: "missing_instruction",
            severity: "error",
            message: "LLM node requires non-empty instruction",
            node_id: "llm1",
          },
        ],
      },
    };
    mockWorkflowApi(wf);
    renderCanvas(wf);

    // Node card uses unified chat surface color and displays an alert icon badge
    const llmCard = await screen.findByTestId("wf-node-llm1");
    expect(llmCard.className).toContain("bg-[#ebebeb]");
    expect(screen.getByTestId("wf-node-issue-llm1")).toBeInTheDocument();
    // Raw English backend message must never be dumped in the UI
    expect(screen.queryByText(/LLM node requires non-empty instruction/)).toBeNull();

    // Clicking the incomplete node opens Dify-style inspector with clear Chinese required callout
    fireEvent.click(llmCard);
    const banner = await screen.findByTestId("workflow-node-issues-banner");
    expect(banner).toHaveTextContent("还有 1 项必填配置待完善");
    expect(banner).toHaveTextContent("用户提示词");

    // Filling the required instruction clears the node alert icon and banner immediately
    const promptInput = screen.getByLabelText("用户提示词");
    fireEvent.change(promptInput, { target: { value: "请围绕 {{inputs.topic}} 撰写简报" } });

    await waitFor(() => {
      expect(screen.queryByTestId("workflow-node-issues-banner")).toBeNull();
      expect(screen.queryByTestId("wf-node-issue-llm1")).toBeNull();
    });
  });

  it("supports shared state schema management, code node validation, and adding ELIF condition branches", async () => {
    const dsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "LangGraph 状态与代码节点测试",
      inputs: { topic: { type: "string" } },
      nodes: [
        { id: "start", type: "input", title: "输入", position: { x: 40, y: 120 } },
        { id: "check", type: "code", title: "规则校验", code: "", position: { x: 320, y: 120 } },
        { id: "gate", type: "condition", title: "分流", expression: "True", position: { x: 600, y: 120 } },
      ],
      edges: [
        { source: "start", target: "check" },
        { source: "check", target: "gate" },
      ],
    };

    const { savedDsls } = mockWorkflowApi(makeWorkflow(dsl));
    renderCanvas(makeWorkflow(dsl));

    // Code node with empty code shows alert icon and Chinese hint
    const codeCard = await screen.findByTestId("wf-node-check");
    expect(screen.getByTestId("wf-node-issue-check")).toBeInTheDocument();
    fireEvent.click(codeCard);
    expect(await screen.findByTestId("workflow-node-issues-banner")).toHaveTextContent("Python 代码");

    // Open 共享状态 tab and add a shared state field
    fireEvent.click(screen.getByRole("button", { name: "共享状态" }));
    const statePanel = await screen.findByTestId("workflow-state-panel");
    expect(statePanel).toHaveTextContent("暂无共享状态字段");
    fireEvent.change(screen.getByLabelText("状态字段名"), { target: { value: "draft" } });
    fireEvent.click(screen.getByRole("button", { name: "添加状态字段" }));

    await waitFor(() => {
      expect(statePanel).toHaveTextContent("state.draft");
      expect(savedDsls.at(-1)?.state_schema?.draft).toBeDefined();
    });

    // Click condition node and add an ELIF branch
    fireEvent.click(screen.getByTestId("wf-node-gate"));
    fireEvent.click(screen.getByRole("button", { name: /添加 ELIF 多路分支/ }));

    await waitFor(() => {
      const latest = savedDsls.at(-1);
      const gateNode = latest?.nodes.find((n) => n.id === "gate");
      expect(gateNode?.cases?.length).toBe(2);
    });
  });

  it("round-trips Dify-style visual condition rules to safe Python AST expressions", () => {
    const expr = serializeConditionRules(
      [
        { id: "1", variable: "inputs.score", op: "gte", value: "80" },
        { id: "2", variable: "nodes.a.output", op: "contains", value: "通过" },
        { id: "3", variable: "inputs.topic", op: "not_empty", value: "" },
      ],
      "and",
    );
    expect(expr).toBe('inputs.score >= 80 and "通过" in nodes.a.output and (inputs.topic != None and inputs.topic != "")');

    const parsed = parseConditionExpression(expr);
    expect(parsed).not.toBeNull();
    expect(parsed?.combinator).toBe("and");
    expect(parsed?.rules.map(({ variable, op, value }) => ({ variable, op, value }))).toEqual([
      { variable: "inputs.score", op: "gte", value: "80" },
      { variable: "nodes.a.output", op: "contains", value: "通过" },
      { variable: "inputs.topic", op: "not_empty", value: "" },
    ]);
  });
});
