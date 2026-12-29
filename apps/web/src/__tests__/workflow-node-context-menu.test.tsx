import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { ModelPicker } from "@/components/ui/model-picker";
import {
  WorkflowNodeContextMenu,
  WorkflowNodeRefChip,
  encodeWorkflowNodeRefs,
  parseWorkflowNodeRefs,
  toReferencedWorkflowNode,
} from "@/features/workflows/WorkflowNodeContextMenu";
import type { WorkflowNodeSpec } from "@/lib/api";

describe("WorkflowNodeContextMenu & Node Reference Chips", () => {
  it("renders 单独运行, 引用, 复制, and red-background 删除 menu items and fires callbacks", () => {
    const spec: WorkflowNodeSpec = {
      id: "code_1",
      type: "code",
      title: "额度预审",
      code: "def main(inputs, nodes, state):\n    return {'ok': True}",
    };
    const onRunSingle = vi.fn();
    const onReference = vi.fn();
    const onDuplicate = vi.fn();
    const onDelete = vi.fn();
    const onClose = vi.fn();

    render(
      <WorkflowNodeContextMenu
        spec={spec}
        x={240}
        y={180}
        readOnly={false}
        canDelete={true}
        runningSingleNode={false}
        canRunSingleNode={true}
        onRunSingle={onRunSingle}
        onReference={onReference}
        onDuplicate={onDuplicate}
        onDelete={onDelete}
        onClose={onClose}
      />,
    );

    const menu = screen.getByTestId("workflow-node-context-menu");
    expect(menu).toBeTruthy();
    expect(menu.textContent).toContain("额度预审");

    const runBtn = screen.getByTestId("node-ctx-run");
    const refBtn = screen.getByTestId("node-ctx-reference");
    const dupBtn = screen.getByTestId("node-ctx-duplicate");
    const delBtn = screen.getByTestId("node-ctx-delete");

    expect(delBtn.className).toContain("bg-red-600");
    expect(delBtn.className).toContain("text-white");

    fireEvent.click(runBtn);
    fireEvent.click(refBtn);
    fireEvent.click(dupBtn);
    fireEvent.click(delBtn);

    expect(onRunSingle).toHaveBeenCalledTimes(1);
    expect(onReference).toHaveBeenCalledTimes(1);
    expect(onDuplicate).toHaveBeenCalledTimes(1);
    expect(onDelete).toHaveBeenCalledTimes(1);
  });

  it("disables duplicate and delete on input start node while keeping run and reference enabled", () => {
    const inputSpec: WorkflowNodeSpec = {
      id: "in_1",
      type: "input",
      title: "OA 审批单入参",
    };

    render(
      <WorkflowNodeContextMenu
        spec={inputSpec}
        x={120}
        y={120}
        readOnly={false}
        canDelete={false}
        runningSingleNode={false}
        canRunSingleNode={true}
        onRunSingle={() => {}}
        onReference={() => {}}
        onDuplicate={() => {}}
        onDelete={() => {}}
        onClose={() => {}}
      />,
    );

    expect((screen.getByTestId("node-ctx-run") as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByTestId("node-ctx-reference") as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByTestId("node-ctx-duplicate") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId("node-ctx-delete") as HTMLButtonElement).disabled).toBe(true);
  });

  it("encodes and parses referenced node prefixes cleanly and renders removable node chips", () => {
    const spec: WorkflowNodeSpec = { id: "in_1", type: "input", title: "OA 审批单入参" };
    const ref = toReferencedWorkflowNode(spec);
    const encoded = encodeWorkflowNodeRefs([ref]);
    const parsed = parseWorkflowNodeRefs(`${encoded}请增加一个费用归属部门字段`);

    expect(parsed.refs).toEqual([{ id: "in_1", type: "input", title: "OA 审批单入参" }]);
    expect(parsed.body).toBe("请增加一个费用归属部门字段");

    const onRemove = vi.fn();
    render(<WorkflowNodeRefChip node={ref} onRemove={onRemove} />);
    expect(screen.getByTestId("workflow-node-ref-chip-in_1").textContent).toContain("OA 审批单入参");
    fireEvent.click(screen.getByTestId("workflow-node-ref-remove-in_1"));
    expect(onRemove).toHaveBeenCalledTimes(1);
  });

  it("portals ModelPicker dropdown to document.body outside overflow-hidden ancestors so metadata footer is never clipped", () => {
    const { container } = render(
      <div className="overflow-hidden" style={{ height: 48 }}>
        <ModelPicker
          value="glm-5"
          models={[
            {
              id: "glm-5",
              name: "glm-5",
              provider: "OpenCode Go",
              description: "1000K 上下文 · 推理",
            },
          ]}
        />
      </div>,
    );

    fireEvent.click(screen.getByRole("button", { name: "模型：glm-5" }));

    const portal = document.body.querySelector('[data-slot="model-picker-portal"]');
    const footer = document.body.querySelector('[data-slot="model-picker-footer"]');
    expect(portal).not.toBeNull();
    expect(footer?.textContent).toContain("1000K 上下文 · 推理");
    // Must be rendered directly into document.body, NOT inside the overflow-hidden ancestor
    expect(container.querySelector('[data-slot="model-picker-portal"]')).toBeNull();
  });
});
