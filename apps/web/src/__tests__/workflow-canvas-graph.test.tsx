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
    // Downstream node MUST NOT be selectable as a variable, though it IS shown in NEXT STEP execution flow
    expect(screen.queryByTitle("nodes.out.output")).toBeNull();
    expect(screen.getByTestId("workflow-next-step-section")).toHaveTextContent("汇总输出");

    // Close picker and select converged node `out`
    fireEvent.click(screen.getByRole("button", { name: "插入变量" }));
    fireEvent.click(screen.getByTestId("wf-node-out"));

    // Convergence helper banner is intentionally omitted to keep the inspector uncluttered
    expect(screen.queryByTestId("workflow-convergence-panel")).toBeNull();

    // Open variable picker on converged node `out`: BOTH branches + inputs must be visible
    fireEvent.click(screen.getByRole("button", { name: "插入变量" }));
    expect(screen.getByTitle("inputs.period")).toBeInTheDocument();
    expect(screen.getByTitle("nodes.a.output")).toBeInTheDocument();
    expect(screen.getByTitle("nodes.b.count")).toBeInTheDocument();
    expect(screen.getByTitle("nodes.b.output")).toBeInTheDocument();

    // Clicking a variable inserts a rendered variable chip for {{nodes.a.output}} into out's instruction
    fireEvent.click(screen.getByTitle("nodes.a.output"));
    const instructionEditor = screen.getByLabelText("任务说明");
    expect(instructionEditor).toHaveAttribute("data-raw-value", "{{nodes.a.output}}");
    expect(instructionEditor.querySelector('[data-wf-var="nodes.a.output"]')).toBeTruthy();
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
    const trueBranchBtn = screen.getByLabelText("在 是否达标 满足分支添加节点");
    expect(screen.getByLabelText("在 是否达标 否则分支添加节点")).toBeInTheDocument();

    // Open step picker on the "满足" branch
    fireEvent.click(trueBranchBtn);
    expect(screen.getByText("从「是否达标」（满足）添加下游节点")).toBeInTheDocument();

    // Picker excludes duplicate "输入", while exposing composable control & resource primitives
    expect(screen.queryByRole("button", { name: /^输入/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^并行/ })).toBeNull();
    expect(screen.getByRole("button", { name: /^分支汇合/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^定时等待/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^批量拆项/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^资源租约/ })).toBeInTheDocument();

    // Pick a tool step on the "满足" branch -> attaches to cursor -> click canvas overlay to place
    fireEvent.click(screen.getByRole("button", { name: /^工具/ }));
    expect(screen.getByTestId("workflow-placement-ghost")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("workflow-placement-overlay"), { clientX: 600, clientY: 140 });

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

    // Node card uses unified neutral theme card surface and displays an alert icon badge
    const llmCard = await screen.findByTestId("wf-node-llm1");
    expect(llmCard.className).toContain("bg-[var(--wf-node-bg)]");
    expect(screen.getByTestId("wf-node-issue-llm1")).toBeInTheDocument();
    // Raw English backend message must never be dumped in the UI
    expect(screen.queryByText(/LLM node requires non-empty instruction/)).toBeNull();

    // Clicking the incomplete node opens Dify-style inspector with clear Chinese required callout
    fireEvent.click(llmCard);
    const banner = await screen.findByTestId("workflow-node-issues-banner");
    expect(banner).toHaveTextContent("待完善");
    expect(banner).toHaveTextContent("用户提示词");

    // Filling the required instruction in the rich template editor clears the node alert icon and banner immediately
    const promptInput = screen.getByLabelText("用户提示词");
    promptInput.textContent = "请围绕 {{inputs.topic}} 撰写简报";
    fireEvent.input(promptInput);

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
        { id: "finance", type: "output", title: "财务会签" },
        { id: "legal", type: "output", title: "法务会签" },
        { id: "direct", type: "output", title: "直通审批" },
      ],
      edges: [
        { source: "start", target: "check" },
        { source: "check", target: "gate" },
        { source: "gate", target: "finance", condition_label: "true" },
        { source: "gate", target: "legal", condition_label: "true" },
        { source: "gate", target: "direct", condition_label: "false" },
      ],
    };

    const { savedDsls } = mockWorkflowApi(makeWorkflow(dsl));
    renderCanvas(makeWorkflow(dsl));

    // Code node with empty code shows alert icon and Chinese hint
    const codeCard = await screen.findByTestId("wf-node-check");
    expect(screen.getByTestId("wf-node-issue-check")).toBeInTheDocument();
    fireEvent.click(codeCard);
    expect(await screen.findByTestId("workflow-node-issues-banner")).toHaveTextContent("Python 代码");

    // Open 系统变量 / 共享状态 panel, expand collapsible 共享状态变量, and add a shared state field
    fireEvent.click(screen.getByRole("button", { name: "共享状态" }));
    const statePanel = await screen.findByTestId("workflow-state-panel");
    expect(statePanel).toHaveTextContent("sys.user_id");
    fireEvent.click(screen.getByTestId("workflow-shared-state-toggle"));
    expect(statePanel).toHaveTextContent("暂无共享状态字段");
    fireEvent.change(screen.getByLabelText("状态字段名"), { target: { value: "draft" } });
    fireEvent.click(screen.getByRole("button", { name: "添加状态字段" }));

    await waitFor(() => {
      expect(statePanel).toHaveTextContent("state.draft");
      expect(savedDsls.at(-1)?.state_schema?.draft).toBeDefined();
    });

    // Click condition node, confirm redundant ELSE info banner is removed, and add an ELIF branch
    fireEvent.click(screen.getByTestId("wf-node-gate"));
    const condBuilder = await screen.findByTestId("workflow-condition-builder");
    expect(condBuilder).not.toHaveTextContent("以上条件均不满足时执行默认分支");
    fireEvent.click(screen.getByTestId("workflow-add-elif-btn"));

    await waitFor(() => {
      const latest = savedDsls.at(-1);
      const gateNode = latest?.nodes.find((n) => n.id === "gate");
      expect(gateNode?.cases?.length).toBe(2);
    });
    const saved = savedDsls.at(-1)!;
    const gate = saved.nodes.find(n => n.id === "gate")!;
    expect(gate.cases![0].expression).toBe("True");
    expect(saved.edges.filter(edge => edge.source === "gate").map(edge => edge.condition_label))
      .toEqual([gate.cases![0].id, gate.cases![0].id, "else"]);
    expect(gate.expression).toBeFalsy();
    fireEvent.click(screen.getByLabelText("移除 CASE 1"));
    await waitFor(() => {
      expect(savedDsls.at(-1)?.edges.filter(edge => edge.source === "gate"))
        .toEqual([{ source: "gate", target: "direct", condition_label: "else" }]);
    });
  });

  it("displays Dify/Coze node parameters, variable bindings, hover highlights, NEXT STEP tree, and real execution metrics only for executed nodes", async () => {
    const dsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "全节点信息表达验收",
      inputs: {
        question: { type: "string", description: "用户问题", required: true },
      },
      nodes: [
        { id: "start", type: "input", title: "输入", position: { x: 20, y: 120 } },
        { id: "kb", type: "knowledge", title: "知识检索", query: "{{inputs.question}}", knowledge_space_ids: ["base"], position: { x: 350, y: 120 } },
        { id: "llm1", type: "llm", title: "智能分析", model_id: "gpt-4o-mini", instruction: "回答 {{inputs.question}} 参考 {{nodes.kb.output}}", position: { x: 680, y: 120 } },
        { id: "out", type: "output", title: "最终输出", artifact_type: "markdown", instruction: "{{nodes.llm1.output}}", position: { x: 1010, y: 120 } },
      ],
      edges: [
        { source: "start", target: "kb" },
        { source: "kb", target: "llm1" },
        { source: "llm1", target: "out" },
      ],
    };

    const wf = makeWorkflow(dsl);
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith(`/workflows/${wf.workflow_id}`)) return Response.json(wf);
      if (url.endsWith(`/workflows/${wf.workflow_id}/runs?limit=20`)) {
        return Response.json([
          {
            workflow_run_id: "wfr_real_metrics_1",
            workflow_id: wf.workflow_id,
            version_id: null,
            workspace_id: "ws_1",
            principal_id: "usr_1",
            trigger_type: "test",
            schedule_id: null,
            status: "COMPLETED",
            inputs: { question: "Q1 进展" },
            outputs: {},
            error_message: null,
            fencing_token: 1,
            started_at: "2026-12-14T08:00:00Z",
            completed_at: "2026-12-14T08:00:02Z",
            created_at: "2026-12-14T08:00:00Z",
            updated_at: "2026-12-14T08:00:02Z",
          },
        ]);
      }
      if (url.endsWith("/workflow-runs/wfr_real_metrics_1")) {
        return Response.json({
          workflow_run_id: "wfr_real_metrics_1",
          workflow_id: wf.workflow_id,
          version_id: null,
          workspace_id: "ws_1",
          principal_id: "usr_1",
          trigger_type: "test",
          schedule_id: null,
          status: "COMPLETED",
          inputs: { question: "Q1 进展" },
          outputs: {},
          error_message: null,
          fencing_token: 1,
          started_at: "2026-12-14T08:00:00Z",
          completed_at: "2026-12-14T08:00:02Z",
          created_at: "2026-12-14T08:00:00Z",
          updated_at: "2026-12-14T08:00:02Z",
          nodes: [
            {
              node_run_id: "nr_kb",
              workflow_run_id: "wfr_real_metrics_1",
              node_id: "kb",
              node_type: "knowledge",
              attempt: 1,
              status: "COMPLETED",
              inputs: {},
              output_text: "命中 5 条依据",
              output_data: { count: 5 },
              artifact_ids: [],
              agent_run_id: null,
              runtime_thread_id: null,
              pending_interaction: null,
              error_message: null,
              side_effect_committed: false,
              started_at: "2026-12-14T08:00:00Z",
              completed_at: "2026-12-14T08:00:00Z",
              metrics: { duration_ms: 210, result_count: 5 },
            },
            {
              node_run_id: "nr_llm",
              workflow_run_id: "wfr_real_metrics_1",
              node_id: "llm1",
              node_type: "llm",
              attempt: 1,
              status: "COMPLETED",
              inputs: {},
              output_text: "Q1 总结完成",
              output_data: {},
              artifact_ids: [],
              agent_run_id: "wfl_1",
              runtime_thread_id: null,
              pending_interaction: null,
              error_message: null,
              side_effect_committed: false,
              started_at: "2026-12-14T08:00:00Z",
              completed_at: "2026-12-14T08:00:01Z",
              metrics: {
                duration_ms: 842,
                model: "gpt-4o-mini",
                usage: { input_tokens: 800, output_tokens: 400, total_tokens: 1200, cached_tokens: 150 },
              },
            },
            {
              node_run_id: "nr_out",
              workflow_run_id: "wfr_real_metrics_1",
              node_id: "out",
              node_type: "output",
              attempt: 0,
              status: "PENDING",
              inputs: {},
              output_text: "",
              output_data: {},
              artifact_ids: [],
              agent_run_id: null,
              runtime_thread_id: null,
              pending_interaction: null,
              error_message: null,
              side_effect_committed: false,
              started_at: null,
              completed_at: null,
              metrics: null,
            },
          ],
        });
      }
      return Response.json([]);
    });

    renderCanvas(wf);

    // Input node displays variable name, type, and required badge directly on card
    const startCard = await screen.findByTestId("wf-node-start");
    expect(startCard).toHaveTextContent("question");
    expect(startCard).toHaveTextContent("必填");

    // LLM card shows model & real compact metrics footer; KB shows hit count + duration; un-run output node has NO metrics footer
    await waitFor(() => {
      expect(screen.getByTestId("wf-node-metrics-llm1")).toHaveTextContent("1.2k tokens · 842ms");
      expect(screen.getByTestId("wf-node-metrics-kb")).toHaveTextContent("5 条结果 · 210ms");
    });
    expect(screen.queryByTestId("wf-node-metrics-out")).toBeNull();

    // Hovering anywhere on KB (including its binding row) uniformly highlights ALL connected edges
    // & direct neighbors (both incoming start->kb AND outgoing kb->llm1) while dimming unrelated out
    const kbBinding = screen.getByTestId("wf-var-binding-kb");
    expect(kbBinding).toHaveTextContent("输入.question");
    fireEvent.mouseEnter(kbBinding);
    expect(screen.getByTestId("wf-node-start")).toHaveAttribute("data-highlighted", "true");
    expect(screen.getByTestId("wf-node-llm1")).toHaveAttribute("data-highlighted", "true");
    expect(screen.getByTestId("wf-node-out")).toHaveAttribute("data-dimmed", "true");
    fireEvent.mouseLeave(screen.getByTestId("wf-node-kb"));

    // Clicking a variable binding inside KB must select KB itself (never hijack selection to upstream start node)
    fireEvent.click(kbBinding);
    expect(await screen.findByDisplayValue("知识检索")).toBeInTheDocument();

    // Clicking LLM node opens 2-tab inspector showing inline variable chips & NEXT STEP on 设置,
    // and real metrics on 上次运行 tab
    fireEvent.click(screen.getByTestId("wf-node-llm1"));
    const llmInspector = await screen.findByTestId("workflow-node-inspector");
    expect(llmInspector.querySelector('[data-wf-var="nodes.kb.output"]')).not.toBeNull();
    expect(screen.getByTestId("workflow-next-step-section")).toHaveTextContent("最终输出");
    fireEvent.click(screen.getByTestId("workflow-inspector-tab-execution"));
    expect(screen.getByTestId("workflow-node-execution-details")).toHaveTextContent("1.2k tokens · 842ms");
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

  it("renders file_parse node card, inspector controls, and HTML artifact preview trigger", async () => {
    const dsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "模板解析与HTML表单预览测试",
      inputs: {
        tpl_file: { type: "file", description: "Excel 模板", required: true },
      },
      state_schema: {
        form_spec: { type: "json", default: {}, reducer: "replace" },
      },
      nodes: [
        { id: "start", type: "input", title: "导入模板", position: { x: 40, y: 120 } },
        {
          id: "parse",
          type: "file_parse",
          title: "解析Excel模板",
          file_source: "{{inputs.tpl_file}}",
          parse_mode: "template",
          position: { x: 320, y: 120 },
        },
        {
          id: "deliver",
          type: "output",
          title: "输出HTML表单",
          artifact_type: "html",
          instruction: "<!DOCTYPE html><html><body><h1>表单</h1></body></html>",
          position: { x: 640, y: 120 },
        },
      ],
      edges: [
        { source: "start", target: "parse" },
        { source: "parse", target: "deliver" },
      ],
    };

    const wf = makeWorkflow(dsl);
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith(`/workflows/${wf.workflow_id}`)) {
        return Response.json(wf);
      }
      if (url.includes(`/workflows/${wf.workflow_id}/runs`)) {
        return Response.json([
          {
            workflow_run_id: "wfr_html_preview_1",
            workflow_id: wf.workflow_id,
            status: "COMPLETED",
            trigger_type: "manual",
            inputs: { tpl_file: "fil_tpl" },
            outputs: {},
            error_message: null,
            started_at: "2026-12-14T10:00:00Z",
            completed_at: "2026-12-14T10:00:02Z",
            created_at: "2026-12-14T10:00:00Z",
          },
        ]);
      }
      if (url.endsWith("/workflow-runs/wfr_html_preview_1")) {
        return Response.json({
          workflow_run_id: "wfr_html_preview_1",
          workflow_id: wf.workflow_id,
          version_id: null,
          workspace_id: "ws_1",
          principal_id: "usr_1",
          status: "COMPLETED",
          trigger_type: "manual",
          schedule_id: null,
          inputs: { tpl_file: "fil_tpl" },
          outputs: {},
          error_message: null,
          fencing_token: 1,
          started_at: "2026-12-14T10:00:00Z",
          completed_at: "2026-12-14T10:00:02Z",
          created_at: "2026-12-14T10:00:00Z",
          updated_at: "2026-12-14T10:00:02Z",
          nodes: [
            {
              node_run_id: "nr_parse",
              workflow_run_id: "wfr_html_preview_1",
              node_id: "parse",
              node_type: "file_parse",
              attempt: 1,
              status: "COMPLETED",
              inputs: {},
              output_text: "解析完成",
              output_data: { format: "xlsx", sheet_count: 2 },
              artifact_ids: [],
              agent_run_id: null,
              runtime_thread_id: null,
              pending_interaction: null,
              error_message: null,
              side_effect_committed: false,
              started_at: "2026-12-14T10:00:00Z",
              completed_at: "2026-12-14T10:00:00.015Z",
              metrics: { duration_ms: 15, file_count: 1, sheet_count: 2 },
              logs: [{ ts: "2026-12-14T10:00:00Z", level: "success", message: "文件解析完成" }],
            },
            {
              node_run_id: "nr_deliver",
              workflow_run_id: "wfr_html_preview_1",
              node_id: "deliver",
              node_type: "output",
              attempt: 1,
              status: "COMPLETED",
              inputs: {},
              output_text: "<!DOCTYPE html><html><body><h1>表单</h1></body></html>",
              output_data: { filename: "企业填报表单.html", artifact_type: "html" },
              artifact_ids: ["fil_html_1"],
              agent_run_id: null,
              runtime_thread_id: null,
              pending_interaction: null,
              error_message: null,
              side_effect_committed: false,
              started_at: "2026-12-14T10:00:01Z",
              completed_at: "2026-12-14T10:00:01.012Z",
              metrics: { duration_ms: 12 },
              logs: [{ ts: "2026-12-14T10:00:01Z", level: "success", message: "已生成成果文件：企业填报表单.html" }],
            },
          ],
        });
      }
      return Response.json([]);
    });

    renderCanvas(wf);

    // file_parse node card renders with parse mode, variable binding, and factual metrics
    const parseCard = await screen.findByTestId("wf-node-parse");
    expect(parseCard).toHaveTextContent("模板结构");
    await waitFor(() => {
      expect(screen.getByTestId("wf-node-metrics-parse")).toHaveTextContent("1 个文件");
    });

    // Clicking output node and switching to 执行详情 tab reveals the HTML preview button
    fireEvent.click(screen.getByTestId("wf-node-deliver"));
    fireEvent.click(await screen.findByTestId("workflow-inspector-tab-execution"));
    expect(await screen.findByTestId("workflow-node-execution-details")).toBeInTheDocument();
    expect(await screen.findByTestId("workflow-preview-html-btn")).toHaveTextContent("预览 HTML");
  });

  it("blocks disconnected nodes from running and allows disconnecting from the next-nodes section", async () => {
    const dsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "连通性强制校验测试",
      inputs: { topic: { type: "string", required: true } },
      nodes: [
        { id: "start", type: "input", title: "输入", position: { x: 40, y: 120 } },
        { id: "analyze", type: "llm", title: "智能分析", instruction: "分析 {{inputs.topic}}", position: { x: 340, y: 120 } },
      ],
      edges: [{ source: "start", target: "analyze" }],
    };

    const wf = makeWorkflow(dsl);
    const { savedDsls } = mockWorkflowApi(wf);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ThemeProvider>
          <ModalHostProvider>
            <WorkflowCanvasDrawer session={SESSION} workflowId={wf.workflow_id} onClose={vi.fn()} />
          </ModalHostProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Initially connected: no validation issue on analyze, next-nodes shows analyze + "添加并行节点"
    fireEvent.click(await screen.findByTestId("wf-node-start"));
    const nextSection = await screen.findByTestId("workflow-next-step-section");
    expect(nextSection).toHaveTextContent("智能分析");
    expect(nextSection).toHaveTextContent("添加并行节点");
    expect(screen.queryByTestId("wf-node-issue-analyze")).toBeNull();
    expect(screen.getByRole("button", { name: /^运行$/ })).not.toBeDisabled();

    // Disconnect start -> analyze directly from the inspector next-nodes section
    fireEvent.click(screen.getByLabelText("断开与 智能分析 的连线"));
    await waitFor(() => {
      expect(savedDsls.at(-1)?.edges).toEqual([]);
      expect(screen.getByTestId("wf-node-issue-analyze")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /^运行$/ })).toBeDisabled();
  });
});

it("submits the schedule before any publication, handles rejection, then deletes and refreshes the list", async () => {
  const workflow = makeWorkflow({
    name: "定时演示", nodes: [{ id: "a", type: "input" }, { id: "b", type: "output" }],
    edges: [{ source: "a", target: "b" }],
  });
  const mutations: string[] = [];
  let scheduled = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (method === "GET") {
      const schedules = scheduled ? [
        { name: "计划一", schedule_id: "sched-1", status: "active", cron_expr: "0 9 * * *", timezone: "UTC" },
      ] : [];
      if (url.endsWith(`/workflows/${workflow.workflow_id}`)) return Response.json({ ...workflow, schedules });
      return Response.json(url.includes("workflow-schedules") ? schedules : []);
    }
    mutations.push(method + " " + url);
    if (url.endsWith("/schedules")) {
      if (!scheduled) {
        scheduled = true;
        return Response.json({ schedule_id: "sched-1" });
      }
      return Response.json({detail: "定时配置无效"}, { status: 422 });
    }
    if (method === "DELETE") {
      scheduled = false;
      return new Response(null, { status: 204 });
    }
    return Response.json({});
  });
  renderCanvas(workflow);
  fireEvent.click(await screen.findByTitle("定时配置"));
  const add = await screen.findByRole("button", { name: "添加定时" });
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  const remove = await screen.findByTitle("删除定时任务");
  expect(mutations).toEqual([`POST /api/v1/workflows/${workflow.workflow_id}/schedules`]);
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  expect(await screen.findByText("定时配置无效")).toBeVisible();
  fireEvent.click(remove);
  await waitFor(() => expect(screen.queryByText("计划一")).toBeNull());
  expect(mutations.at(-1)).toBe("DELETE /api/v1/workflow-schedules/sched-1");
});
