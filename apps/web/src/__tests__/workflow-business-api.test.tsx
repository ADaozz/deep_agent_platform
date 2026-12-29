import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";
import {
  WorkflowFieldBatchModal,
  type BatchInputResult,
  type BatchOutputResult,
} from "@/features/workflows/WorkflowFieldBatchModal";
import { WorkflowVersionSwitcher } from "@/features/workflows/WorkflowVersionSwitcher";
import { availableStepPickerItems } from "@/features/workflows/workflowGraph";
import { buildWorkflowValidationSummary } from "@/features/workflows/workflowValidation";
import type { WorkflowDSL } from "@/lib/api";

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

    // Switch to XML and set root
    fireEvent.click(screen.getByTestId("batch-format-xml"));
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
});
