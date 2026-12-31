import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModalHostProvider } from "@/components/modal/ModalHost";
import { ConditionVisualEditor } from "@/features/workflows/WorkflowConditionEditor";
import {
  WorkflowFieldBatchModal,
  type BatchInputResult,
  type BatchOutputResult,
} from "@/features/workflows/WorkflowFieldBatchModal";
import { HumanReviewSettingsSection } from "@/features/workflows/WorkflowHumanReviewSettings";
import { WorkflowNodeInspector } from "@/features/workflows/WorkflowNodeInspector";
import { WorkflowNodeSettings } from "@/features/workflows/WorkflowNodeSettings";
import { WorkflowRunsTabView } from "@/features/workflows/WorkflowRunsTabView";
import { WorkflowVersionSwitcher } from "@/features/workflows/WorkflowVersionSwitcher";
import { availableStepPickerItems } from "@/features/workflows/workflowGraph";
import { buildWorkflowValidationSummary } from "@/features/workflows/workflowValidation";
import type { AuthSession, WorkflowDSL, WorkflowItem } from "@/lib/api";

const TEST_SESSION: AuthSession = {
  token: "tok_test",
  tenantId: "ten_1",
  workspaceId: "ws_1",
  principalId: "usr_1",
  email: "admin@example.com",
  displayName: "Admin",
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Workflow Business API UI & Disabled HTTP Nodes", () => {
  it("grays out and disables http_api_request and http_web_collect in step picker", () => {
    const dsl: WorkflowDSL = {
      name: "审批流",
      nodes: [
        { id: "in_1", type: "input" },
        { id: "out_1", type: "output" },
      ],
      edges: [{ source: "in_1", target: "out_1" }],
    };
    const items = availableStepPickerItems(dsl, false);
    const apiItem = items.find((i) => i.key === "http_api_request");
    const webItem = items.find((i) => i.key === "http_web_collect");
    expect(apiItem?.disabled).toBe(true);
    expect(apiItem?.disabledReason).toBe("已禁用");
    expect(webItem?.disabled).toBe(true);
    expect(webItem?.disabledReason).toBe("已禁用");
    const llmItem = items.find((i) => i.key === "llm");
    expect(llmItem?.disabled).toBeFalsy();
  });

  it("reports validation error for legacy http_request nodes", () => {
    const dsl: WorkflowDSL = {
      name: "旧流程",
      nodes: [
        { id: "in_1", type: "input" },
        { id: "http_1", type: "http_request", http_url: "https://example.com" },
        { id: "out_1", type: "output" },
      ],
      edges: [
        { source: "in_1", target: "http_1" },
        { source: "http_1", target: "out_1" },
      ],
    };
    const summary = buildWorkflowValidationSummary(dsl, [], true);
    expect(summary.errorCount).toBeGreaterThanOrEqual(1);
    const httpIssues = summary.byNode.get("http_1") ?? [];
    expect(httpIssues.some((i) => i.code === "disabled_node_type" && i.severity === "error")).toBe(true);
  });

  it("adds multiple input fields including unified file field and SelectMenu types in a single batch confirmation", () => {
    const resolve = vi.fn();
    const dismiss = vi.fn();

    render(
      <WorkflowFieldBatchModal
        mode="input"
        initialInputs={{}}
        resolve={resolve}
        dismiss={dismiss}
      />,
    );

    // No separate external carry-files toggle outside the field list
    expect(screen.queryByTestId("batch-carry-files-toggle")).toBeNull();
    expect(screen.queryByTestId("batch-file-transfer-settings")).toBeNull();
    expect(screen.getByTestId("batch-format-json")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("batch-row-key-0")).toHaveClass("bg-transparent");
    expect(screen.getByTestId("batch-row-type-0")).toHaveClass("bg-transparent", "dark:bg-transparent");

    // Switch to XML and set root
    fireEvent.click(screen.getByTestId("batch-format-xml"));
    expect(screen.getByTestId("batch-format-xml")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("batch-format-json")).toHaveAttribute("aria-pressed", "false");
    fireEvent.change(screen.getByTestId("batch-xml-root-input"), { target: { value: "expenseRequest" } });

    // Fill first row, add second row and choose Number via SelectMenu, then add a unified File field row
    fireEvent.change(screen.getByTestId("batch-row-key-0"), { target: { value: "order_id" } });
    fireEvent.change(screen.getByTestId("batch-row-desc-0"), { target: { value: "单据编号" } });

    fireEvent.click(screen.getByTestId("batch-add-field-row"));
    fireEvent.change(screen.getByTestId("batch-row-key-1"), { target: { value: "amount" } });
    fireEvent.click(screen.getByTestId("batch-row-type-1"));
    fireEvent.click(screen.getByRole("option", { name: "Number (数字)" }));

    fireEvent.click(screen.getByTestId("batch-add-file-row"));
    fireEvent.change(screen.getByTestId("batch-row-key-2"), { target: { value: "invoice_file" } });
    fireEvent.change(screen.getByTestId("batch-row-desc-2"), { target: { value: "发票附件" } });
    expect(screen.getByTestId("batch-file-transfer-settings")).toBeTruthy();
    expect(screen.getByTestId("batch-file-transfer-settings").className).not.toMatch(/\bbg-/);

    fireEvent.click(screen.getByTestId("batch-fields-confirm-btn"));

    expect(resolve).toHaveBeenCalledTimes(1);
    const result = resolve.mock.calls[0][0] as BatchInputResult;
    expect(Object.keys(result.inputs)).toEqual(["order_id", "amount", "invoice_file"]);
    expect(result.inputs.amount.type).toBe("number");
    expect(result.inputs.invoice_file.type).toBe("file");
    expect(result.inputContract.format).toBe("xml");
    expect(result.inputContract.xml_root).toBe("expenseRequest");
    expect(result.inputContract.carry_files).toBe(true);
  });

  it("imports multiple output fields from JSON sample and saves mappings in one batch", () => {
    const resolve = vi.fn();
    const dismiss = vi.fn();

    render(
      <WorkflowFieldBatchModal
        mode="output"
        initialOutputFields={{}}
        variables={[{ path: "nodes.rev_1.approved", label: "是否通过", group: "财务审批", kind: "boolean" }]}
        resolve={resolve}
        dismiss={dismiss}
      />,
    );

    fireEvent.click(screen.getByTestId("batch-sample-import-toggle"));
    expect(screen.getByTestId("batch-sample-textarea")).toHaveClass("bg-transparent");
    expect(screen.getByTestId("batch-sample-textarea").parentElement?.className).not.toMatch(/\bbg-/);
    fireEvent.change(screen.getByTestId("batch-sample-textarea"), {
      target: { value: '{"approved": true, "comment": "ok", "score": 98}' },
    });
    fireEvent.click(screen.getByTestId("batch-sample-replace-btn"));

    fireEvent.change(screen.getByTestId("batch-row-template-0"), {
      target: { value: "{{nodes.rev_1.approved}}" },
    });
    fireEvent.click(screen.getByTestId("batch-fields-confirm-btn"));

    expect(resolve).toHaveBeenCalledTimes(1);
    const result = resolve.mock.calls[0][0] as BatchOutputResult;
    expect(Object.keys(result.outputFields)).toEqual(["approved", "comment", "score"]);
    expect(result.outputFields.approved.type).toBe("boolean");
    expect(result.outputFields.approved.value_template).toBe("{{nodes.rev_1.approved}}");
    expect(result.outputFields.score.type).toBe("number");
  });

  it("keeps 当前草稿 on version switcher while running so header only shows one 运行中 button", () => {
    const { rerender } = render(
      <WorkflowVersionSwitcher
        versions={[]}
        selectedVersionId={null}
        publishedVersionId={null}
        isRunning={false}
        onSelectVersion={vi.fn()}
        onRenameVersion={vi.fn()}
      />,
    );
    expect(screen.getByTestId("workflow-version-switcher")).toHaveTextContent("当前草稿");

    rerender(
      <WorkflowVersionSwitcher
        versions={[]}
        selectedVersionId={null}
        publishedVersionId={null}
        isRunning={true}
        onSelectVersion={vi.fn()}
        onRenameVersion={vi.fn()}
      />,
    );
    expect(screen.getByTestId("workflow-version-switcher")).toHaveTextContent("当前草稿");
    expect(screen.getByTestId("workflow-version-switcher")).not.toHaveTextContent("运行中");
    fireEvent.click(screen.getByTestId("workflow-version-switcher"));
    expect(screen.getByTestId("workflow-version-option-draft")).toHaveTextContent("运行中");
  });

  it("renders [x] badge and variable name inside one unified chip block in ConditionVisualEditor", () => {
    render(
      <ConditionVisualEditor
        spec={{ id: "cond_1", type: "condition", title: "金额路由", expression: "inputs.amount >= 50000" }}
        variables={[{ path: "inputs.amount", label: "金额", group: "工作流输入", kind: "number" }]}
        onUpdateNode={vi.fn()}
      />,
    );
    const unifiedChip = screen.getByTestId("condition-rule-var-0");
    expect(unifiedChip).toHaveTextContent("x");
    expect(unifiedChip).toHaveTextContent("inputs.amount");
    // No separate external [x] sibling outside the variable chip button
    expect(unifiedChip.parentElement?.children.length).toBe(1);

    // Clicking opens grouped searchable Dify-style variable menu with group heading & right-aligned type badge
    fireEvent.click(unifiedChip);
    const menu = screen.getByTestId("condition-rule-var-0-menu");
    expect(menu).toHaveTextContent("工作流输入");
    expect(menu).toHaveTextContent("amount");
    expect(menu).toHaveTextContent("Number");
  });

  it("supports configuring Code node input variables, output variables, retry switch, and exception policy", () => {
    const onUpdateNode = vi.fn();
    const dsl: WorkflowDSL = {
      name: "代码节点测试",
      inputs: { amount: { type: "number", required: true } },
      nodes: [
        { id: "in_1", type: "input" },
        {
          id: "code_1",
          type: "code",
          title: "代码执行",
          code: "def main(arg1):\n    return {'result': arg1}",
          input_mapping: { arg1: "{{inputs.amount}}" },
          output_schema: { result: { type: "string", required: true } },
        },
      ],
      edges: [{ source: "in_1", target: "code_1" }],
    };
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json([]));

    render(
      <QueryClientProvider client={qc}>
        <ModalHostProvider>
          <WorkflowNodeSettings
            session={TEST_SESSION}
            workflowId="wf_code"
            dsl={dsl}
            spec={dsl.nodes[1]}
            readOnly={false}
            scopedVariables={[{ path: "inputs.amount", label: "amount", group: "工作流输入", kind: "number" }]}
            incomingSources={[dsl.nodes[0]]}
            nodeIssues={[]}
            onUpdateNode={onUpdateNode}
            onCommitDsl={vi.fn()}
            onCloseDetails={vi.fn()}
          />
        </ModalHostProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId("code-input-vars-section")).toBeInTheDocument();
    expect(screen.getByTestId("code-output-vars-section")).toBeInTheDocument();
    expect(screen.getByTestId("code-input-var-0")).toHaveTextContent("inputs.amount");

    fireEvent.click(screen.getByTestId("code-add-input-btn"));
    expect(onUpdateNode).toHaveBeenCalledWith({
      input_mapping: { arg1: "{{inputs.amount}}", arg2: "" },
    });

    fireEvent.click(screen.getByTestId("code-add-output-btn"));
    expect(onUpdateNode).toHaveBeenCalledWith({
      output_schema: {
        result: { type: "string", required: true },
        result_2: { type: "string", description: "", required: true },
      },
    });

    fireEvent.click(screen.getByTestId("code-retry-switch"));
    expect(onUpdateNode).toHaveBeenCalledWith({
      retry_policy: { max_attempts: 3, backoff_seconds: 5, retry_on_side_effect: false },
    });

    // Clearing and typing a new variable name must not snap back while empty
    const inNameInput = screen.getByLabelText("输入变量名 1") as HTMLInputElement;
    fireEvent.change(inNameInput, { target: { value: "" } });
    expect(inNameInput.value).toBe("");
    fireEvent.change(inNameInput, { target: { value: "total_amt" } });
    expect(onUpdateNode).toHaveBeenCalledWith({
      input_mapping: { total_amt: "{{inputs.amount}}" },
    });
  });

  it("configures zero-PII external approver policy, non-PII role code, status_text, and Return-Intent commands", async () => {
    const onUpdateNode = vi.fn();
    const onCommitDsl = vi.fn();
    const dsl: WorkflowDSL = {
      name: "采购审批",
      external_roles: [],
      nodes: [
        { id: "in_1", type: "input" },
        { id: "rev_1", type: "human_review", title: "财务复核" },
      ],
      edges: [{ source: "in_1", target: "rev_1" }],
    };
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json([
        { principal_id: "usr_zhang", display_name: "张三", email: "zhang@example.com", role: "member" },
        { principal_id: "usr_li", display_name: "李四", email: "li@example.com", role: "member" },
      ]),
    );

    render(
      <QueryClientProvider client={qc}>
        <ModalHostProvider>
          <HumanReviewSettingsSection
            session={TEST_SESSION}
            dsl={dsl}
            spec={dsl.nodes[1]}
            scopedVariables={[{ path: "inputs.amount", label: "amount", group: "工作流输入", kind: "number" }]}
            workflowTools={[]}
            onUpdateNode={onUpdateNode}
            onCommitDsl={onCommitDsl}
          />
        </ModalHostProvider>
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByTestId("human-approver-mode-external"));
    expect(screen.getByTestId("human-review-external-policy")).toBeInTheDocument();
    // Misleading approval_mode dropdown removed in favor of composable parallel+merge
    expect(screen.queryByTestId("human-approval-mode-select")).toBeNull();

    // Switch back to platform mode and verify '+ 添加审批人…' is strictly a placeholder, NOT a dropdown option
    fireEvent.click(screen.getByTestId("human-approver-mode-platform"));
    const addApproverTrigger = await screen.findByTestId("human-add-approver-select");
    expect(addApproverTrigger).toHaveTextContent("+ 添加审批人…");
    fireEvent.click(addApproverTrigger);
    const optionTexts = screen.getAllByRole("option").map((el) => el.textContent ?? "");
    expect(optionTexts.some((t) => t.includes("+ 添加审批人"))).toBe(false);
    expect(optionTexts.some((t) => t.includes("张三"))).toBe(true);
    fireEvent.click(screen.getByRole("option", { name: /张三/ }));
    expect(onUpdateNode).toHaveBeenCalledWith({ reviewer_principal_ids: ["usr_zhang"] });
    fireEvent.click(screen.getByTestId("human-approver-mode-external"));

    fireEvent.click(screen.getByTestId("human-assignee-policy-type"));
    fireEvent.click(screen.getByRole("option", { name: "外部角色 / 审批组编码" }));
    expect(onUpdateNode).toHaveBeenCalledWith(
      expect.objectContaining({
        assignee_policy: expect.objectContaining({ type: "role" }),
      }),
    );

    fireEvent.change(screen.getByTestId("human-status-text-input"), {
      target: { value: "待财务审核组审批" },
    });
    expect(onUpdateNode).toHaveBeenCalledWith({ status_text: "待财务审核组审批" });

    // Add a Return-Intent command
    fireEvent.click(screen.getByTestId("human-review-more-options-toggle"));
    expect(screen.getByTestId("emit-command-code-input")).toHaveClass("bg-transparent");
    expect(screen.getByTestId("emit-command-params-input")).toHaveClass("bg-transparent");
    expect(screen.getByTestId("emit-command-params-input").parentElement?.className).not.toMatch(/\bbg-/);
    fireEvent.change(screen.getByTestId("emit-command-code-input"), { target: { value: "freeze_budget" } });
    fireEvent.change(screen.getByTestId("emit-command-params-input"), {
      target: { value: '{"amount":"{{inputs.amount}}"}' },
    });
    fireEvent.click(screen.getByTestId("emit-command-add-btn"));
    expect(onUpdateNode).toHaveBeenCalledWith({
      emit_commands: [{ code: "FREEZE_BUDGET", params: { amount: "{{inputs.amount}}" } }],
    });
  });

  it.each(["prod", "test"])("isolates external API runs and selects the linked %s environment", async environment => {
    const wf: WorkflowItem = {
      workflow_id: "wf_iso",
      tenant_id: "ten_1",
      workspace_id: "ws_1",
      project_id: null,
      owner_principal_id: "usr_1",
      visibility: "tenant",
      name: "多级审批流",
      description: "",
      draft_dsl: {
        name: "多级审批流",
        nodes: [
          { id: "in_1", type: "input", title: "输入" },
          { id: "rev_1", type: "human_review", title: "财务审核" },
        ],
        edges: [{ source: "in_1", target: "rev_1" }],
      },
      latest_version_num: 1,
      published_version_id: "wfv_1",
      source_conversation_id: null,
      source_branch_id: null,
      archived: false,
      created_at: "2026-12-30T00:00:00Z",
      updated_at: "2026-12-30T00:00:00Z",
      versions: [
        {
          version_id: "wfv_1",
          workflow_id: "wf_iso",
          version_num: 1,
          dsl: {
            name: "多级审批流",
            nodes: [
              { id: "in_1", type: "input", title: "输入" },
              { id: "rev_1", type: "human_review", title: "财务审核" },
            ],
            edges: [{ source: "in_1", target: "rev_1" }],
          },
          dsl_hash: "abcdef1234567890",
          created_by: "usr_1",
          created_at: "2026-12-30T00:00:00Z",
        },
      ],
    };

    const extRun = {
      workflow_run_id: "wfr_ext_1",
      workflow_id: "wf_iso",
      version_id: "wfv_1",
      workspace_id: "ws_1",
      principal_id: "usr_1",
      trigger_type: "api",
      execution_channel: "external_api",
      environment,
      business_key: "PO-65000",
      revision: 5,
      schedule_id: null,
      status: "WAITING_APPROVAL",
      inputs: { amount: 65000 },
      outputs: {},
      error_message: null,
      started_at: "2026-12-30T01:00:00Z",
      completed_at: null,
      created_at: "2026-12-30T01:00:00Z",
      updated_at: "2026-12-30T01:00:01Z",
      nodes: [
        {
          node_run_id: "nr_rev_1",
          workflow_run_id: "wfr_ext_1",
          node_id: "rev_1",
          node_type: "human_review",
          attempt: 1,
          status: "WAITING_APPROVAL",
          inputs: {},
          output_text: "",
          output_data: {},
          artifact_ids: [],
          agent_run_id: null,
          runtime_thread_id: null,
          pending_interaction: {
            task_id: "wft_ext_1",
            status_text: "待财务审核组审批",
            approval_mode: "any_one",
            assignee_policy: { type: "role", code: "FINANCE_AUDITOR", label: "财务审核组" },
          },
          error_message: null,
          side_effect_committed: false,
          started_at: "2026-12-30T01:00:00Z",
          completed_at: null,
        },
      ],
    };

    const intRun = {
      ...extRun,
      workflow_run_id: "wfr_int_1",
      trigger_type: "manual",
      execution_channel: "internal",
      business_key: "INT-001",
    };

    let approvedByOA = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/workflows/wf_iso/runs")) {
        return Response.json([extRun, intRun, {
          ...extRun, workflow_run_id: "wfr_rejected", business_key: "PO-30", status: "COMPLETED",
          outputs: { business_outcome: "rejected" },
        }]);
      }
      if (url.includes("/workflow-runs/wfr_ext_1/approvals")) return Response.json([{
        task_id: "wft_ext_1", node_id: "rev_1", status: approvedByOA ? "completed" : "pending",
        decision: approvedByOA ? "approve" : null, decided_by_label: approvedByOA ? "财务终审人" : null,
      }]);
      if (url.includes("/workflow-runs/wfr_ext_1")) return Response.json(approvedByOA ? {
        ...extRun, revision: 7, status: "COMPLETED", outputs: { business_outcome: "approved" },
        nodes: [{ ...extRun.nodes[0], status: "COMPLETED", pending_interaction: null }],
      } : extRun);
      return Response.json([]);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <WorkflowRunsTabView
          session={TEST_SESSION}
          workflow={wf}
          selectedRunId="wfr_ext_1"
          selectedNodeId={null}
          onSelectRun={vi.fn()}
          onSelectNode={vi.fn()}
        />
      </QueryClientProvider>,
    );

    // External API run renders strictly read-only card and hides in-platform Approve/Reject buttons
    const roCard = await screen.findByTestId("runs-external-readonly-card");
    expect(roCard).toHaveTextContent("待财务审核组审批");
    expect(roCard).toHaveTextContent("财务审核组");
    expect(roCard).toHaveTextContent("或签");
    expect(screen.queryByTestId("runs-pending-approval-card")).toBeNull();
    expect(screen.getByTestId("runs-detail-channel-badge")).toHaveTextContent("外部 API");
    expect(screen.getByTestId(environment === "prod" ? "runs-scope-prod" : "runs-scope-non_prod"))
      .toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("runs-row-wfr_ext_1")).toHaveAttribute("aria-current", "true");
    expect(screen.queryByRole("button", {name: "取消"})).toBeNull();
    expect(screen.getByTestId("runs-row-wfr_rejected")).toHaveTextContent("已驳回");

    // Channel filter strictly isolates internal vs external_api runs of the exact same version v1
    fireEvent.click(screen.getByTestId("runs-channel-internal"));
    await waitFor(() => {
      expect(screen.queryByTestId("runs-row-wfr_ext_1")).toBeNull();
      expect(screen.getByTestId("runs-row-wfr_int_1")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("runs-channel-external_api"));
    await waitFor(() => {
      expect(screen.getByTestId("runs-row-wfr_ext_1")).toBeInTheDocument();
      expect(screen.queryByTestId("runs-row-wfr_int_1")).toBeNull();
    });
    // The external decision changes the run between detail polls. The list can lag behind.
    const step = screen.getByTestId("timeline-step-rev_1");
    expect(step).toHaveTextContent("待处理");
    approvedByOA = true;
    await act(() => qc.invalidateQueries({ queryKey: ["workflow-run-detail"] }));
    await waitFor(() => expect(step).toHaveTextContent("财务终审人 · 已批准"));
    expect(step).not.toHaveTextContent("待处理");
    expect(screen.getByTestId("runs-row-wfr_ext_1")).toHaveTextContent("已批准");
    expect(screen.queryByTestId("runs-external-readonly-card")).toBeNull();
  });

  it("validates required fields and template refs on timer, for_each, resource_lease, and merge(quorum) nodes", () => {
    const dsl: WorkflowDSL = {
      name: "原语静态校验测试",
      inputs: { ip_list: { type: "array", required: true } },
      nodes: [
        { id: "in_1", type: "input" },
        { id: "t_1", type: "timer", timer_mode: "until", timer_until: "" },
        { id: "fe_1", type: "for_each", items_source: "" },
        { id: "rl_1", type: "resource_lease", lease_action: "claim", lease_resource_type: "", lease_keys_source: "" },
        { id: "m_1", type: "merge", merge_join_mode: "quorum", merge_quorum: 0 },
      ],
      edges: [
        { source: "in_1", target: "t_1" },
        { source: "t_1", target: "fe_1" },
        { source: "fe_1", target: "rl_1" },
        { source: "rl_1", target: "m_1" },
      ],
    };
    const summary = buildWorkflowValidationSummary(dsl, [], true);
    expect(summary.byNode.get("t_1")?.some((i) => i.code === "missing_timer_until")).toBe(true);
    expect(summary.byNode.get("fe_1")?.some((i) => i.code === "missing_for_each_items")).toBe(true);
    expect(summary.byNode.get("rl_1")?.some((i) => i.code === "missing_lease_resource_type")).toBe(true);
    expect(summary.byNode.get("rl_1")?.some((i) => i.code === "missing_lease_keys")).toBe(true);
    expect(summary.byNode.get("m_1")?.some((i) => i.code === "invalid_merge_quorum")).toBe(true);
  });

  it("enforces strict read-only mode on published version snapshots in WorkflowNodeInspector", () => {
    const onUpdateNode = vi.fn();
    const dsl: WorkflowDSL = {
      name: "采购审批流",
      inputs: { order_no: { type: "string", required: true } },
      nodes: [
        { id: "in_1", type: "input", title: "入参" },
        {
          id: "out_1",
          type: "output",
          title: "批准入账输出",
          status_text: "审批全部通过，已生成待打款应付凭证",
          output_fields: {
            order_no: { type: "string", required: true, value_template: "{{inputs.order_no}}" },
          },
          emit_commands: [{ code: "MARK_PAYABLE", params: { order_no: "{{inputs.order_no}}" } }],
        },
      ],
      edges: [{ source: "in_1", target: "out_1" }],
    };
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json([]));

    render(
      <QueryClientProvider client={qc}>
        <ModalHostProvider>
          <WorkflowNodeInspector
            session={TEST_SESSION}
            workflowId="wf_ro"
            dsl={dsl}
            spec={dsl.nodes[1]}
            readOnly={true}
            scopedVariables={[{ path: "inputs.order_no", label: "order_no", group: "工作流输入", kind: "string" }]}
            incomingSources={[dsl.nodes[0]]}
            nodeIssues={[]}
            selectedRunNode={null}
            selectedRunId={null}
            onUpdateNode={onUpdateNode}
            onCommitDsl={vi.fn()}
            onSelectNode={vi.fn()}
            onDeleteNode={vi.fn()}
            onOpenStepPicker={vi.fn()}
            onResumeFailed={vi.fn()}
            onRunSingleNode={vi.fn()}
            onDownloadFile={vi.fn()}
            onCloseDetails={vi.fn()}
            canRunSingleNode={true}
          />
        </ModalHostProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId("workflow-inspector-readonly-badge")).toHaveTextContent("只读");
    // No edit/add/delete/run controls rendered in read-only snapshot mode
    expect(screen.queryByTestId("workflow-inspector-run-node-btn")).toBeNull();
    expect(screen.queryByTestId("output-batch-config-btn")).toBeNull();
    expect(screen.queryByTestId("output-apply-approval-preset-btn")).toBeNull();
    expect(screen.queryByTestId("emit-command-code-input")).toBeNull();
    expect(screen.queryByTestId("emit-command-add-btn")).toBeNull();
    expect(screen.queryByLabelText("删除输出字段 order_no")).toBeNull();
    expect(screen.queryByLabelText("删除业务指令 MARK_PAYABLE")).toBeNull();
    expect(screen.getByLabelText("输出对外终态文案")).toBeDisabled();
    // Advanced settings toggle remains clickable so users can inspect read-only config
    fireEvent.click(screen.getByTestId("workflow-inspector-advanced-toggle"));
    expect(screen.getByTestId("workflow-inspector-advanced-panel")).toBeInTheDocument();
  });
});
