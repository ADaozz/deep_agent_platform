import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { expect, it, vi } from "vitest";
import type { WorkflowNodeSpec } from "@/lib/api";
import { ConditionVisualEditor } from "./WorkflowConditionEditor";
import { WorkflowReadOnlyContext } from "./WorkflowFields";
import { parseConditionExpression, serializeConditionRules } from "./workflowConditions";

const threshold = "inputs.amount >= 50000";
const spec: WorkflowNodeSpec = { id: "check", type: "condition", title: "判断", expression: threshold };

function Editor({ initial = spec }: { initial?: WorkflowNodeSpec }) {
  const [node, setNode] = useState(initial);
  return (
    <>
      <ConditionVisualEditor spec={node} variables={[]} onUpdateNode={(patch) => setNode({ ...node, ...patch })} />
      <output>{node.expression}</output>
    </>
  );
}

it("preserves Python precedence, quoted values, and explicit subgroups when editing a threshold", () => {
  const expression = `inputs.id == "001" or ${threshold} and (inputs.tag == 'true' or "a and (b)" in nodes["step-1"].output)`;
  render(<Editor initial={{ ...spec, expression }} />);
  const amount = screen.getByLabelText("条件 2.1 比较值");
  amount.focus();
  fireEvent.change(amount, { target: { value: "60000" } });
  expect(amount).toHaveFocus();
  expect(screen.getByRole("status").textContent).toBe(
    'inputs.id == "001" or (inputs.amount >= 60000 and (inputs.tag == "true" or "a and (b)" in nodes["step-1"].output))',
  );
});

it("adds and removes an OR group without applying unfinished edits or changing a blank threshold to zero", () => {
  render(<Editor />);
  fireEvent.click(screen.getByText("添加条件组"));
  const group = within(screen.getByRole("group", { name: "条件组 2" }));
  const variable = group.getByLabelText("条件 2.1 变量");
  variable.focus();
  fireEvent.change(variable, { target: { value: "inputs.region" } });
  expect(variable).toHaveFocus();
  expect(screen.getByRole("status").textContent).toBe(threshold);
  expect(screen.getByRole("alert")).toHaveTextContent("未应用");
  fireEvent.change(group.getByLabelText("条件 2.1 比较值"), { target: { value: "华东" } });
  fireEvent.click(group.getByText("添加条件"));
  fireEvent.change(group.getByLabelText("条件 2.2 变量"), { target: { value: "inputs.region" } });
  fireEvent.change(group.getByLabelText("条件 2.2 比较值"), { target: { value: "华南" } });
  expect(screen.getByRole("status").textContent).toBe(`${threshold} and (inputs.region == "华东" or inputs.region == "华南")`);
  fireEvent.click(group.getByText("全部满足"));
  expect(screen.getByRole("status").textContent).toContain('inputs.region == "华东" and inputs.region == "华南"');
  fireEvent.click(group.getByLabelText("删除条件组 2"));
  fireEvent.change(screen.getByLabelText("条件 1 比较值"), { target: { value: "" } });
  expect(screen.getByRole("status").textContent).toBe(threshold);
});

it("keeps unsupported expressions in source mode and prevents accidental replacement", () => {
  const expression = "inputs.total >= state.limit and inputs.enabled == True";
  render(<Editor initial={{ ...spec, expression }} />);
  expect(screen.getByLabelText("条件表达式")).toHaveValue(expression);
  expect(screen.queryByText("添加条件")).toBeNull();
  expect(screen.getByTitle("切换回可视化条件")).toBeDisabled();
  expect(screen.getByRole("status").textContent).toBe(expression);
});

it("writes a numeric threshold from the variable picker only to the edited branch", () => {
  const original = { id: "north", expression: 'inputs.region == "北区"' };
  const onUpdateNode = vi.fn();
  render(
    <ConditionVisualEditor
      spec={{ ...spec, cases: [original, { id: "amount", expression: "" }] }}
      variables={[{ path: "inputs.amount", label: "金额", group: "输入", kind: "number" }]}
      onUpdateNode={onUpdateNode}
    />,
  );
  const second = within(screen.getAllByRole("group", { name: "分支条件" })[1]);
  fireEvent.click(second.getByText("添加条件"));
  fireEvent.click(second.getByLabelText("条件 1 变量"));
  fireEvent.click(screen.getByTitle("inputs.amount"));
  fireEvent.click(second.getByLabelText("条件 1 运算符"));
  expect(screen.queryByRole("option", { name: "包含" })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: "大于等于" }));
  expect(onUpdateNode).not.toHaveBeenCalled();
  fireEvent.change(second.getByLabelText("条件 1 比较值"), { target: { value: "50000" } });
  expect(onUpdateNode).toHaveBeenCalledWith({ cases: [original, { id: "amount", expression: threshold }] });
});

it("renders nested groups read-only without mutation controls", () => {
  const expression = `${threshold} and (inputs.enabled == True or not inputs.name)`;
  render(
    <WorkflowReadOnlyContext.Provider value>
      <ConditionVisualEditor spec={{ ...spec, expression }} variables={[]} onUpdateNode={vi.fn()} />
    </WorkflowReadOnlyContext.Provider>,
  );
  expect(screen.getByLabelText("条件 2.1 运算符")).toBeDisabled();
  expect(screen.queryByText("添加条件组")).toBeNull();
  expect(screen.queryByLabelText(/删除/)).toBeNull();
});

it("round-trips escaped quotes and rejects ambiguous paths, chained comparisons and invalid numbers", () => {
  const expression = String.raw`inputs.s == 'it\'s "A" or B' and (inputs.name != None and inputs.name != "")`;
  const parsed = parseConditionExpression(expression)!;
  expect(serializeConditionRules(parsed.rules, parsed.combinator)).toBe(
    String.raw`inputs.s == "it's \"A\" or B" and (inputs.name != None and inputs.name != "")`,
  );
  for (const raw of ['inputs["a.b"] == 2', "inputs.a > 0 < 5", "inputs.a == 1 or", "inputs.a >= 01"]) {
    expect(parseConditionExpression(raw)).toBeNull();
  }
  expect(serializeConditionRules([{ id: "r", variable: "inputs.a", op: "gte", value: "0 or True" }], "and")).toBe("");
});
