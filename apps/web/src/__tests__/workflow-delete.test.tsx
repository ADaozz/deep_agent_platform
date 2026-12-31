import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import React from "react";
import { afterEach, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { WorkflowDetailView } from "@/features/workflows/WorkflowDetailView";
import { WorkflowsHomeView } from "@/features/workflows/WorkflowsHomeView";
import { ThemeProvider } from "@/lib/theme";

const session = {
  token: "token", tenantId: "tenant", workspaceId: "space", principalId: "user",
  displayName: "Alice", email: "alice@example.com",
};
const workflow = {
  workflow_id: "wf_1", name: "采购周报", can_delete: true, can_edit: true, archived: false,
  updated_at: "2026-12-30T12:34:56.123456+08:00", external_usage: [],
  draft_dsl: {
    schema_version: "1.0", name: "采购周报",
    nodes: [{ id: "start", type: "input", title: "开始" }], edges: [],
  },
};
const detailKey = ["workflow", "tenant", "wf_1", "user"];
const sidebarKey = ["workflows", "tenant", "user", "space"];

afterEach(() => {
  vi.restoreAllMocks();
});

function mount(
  tab: "list" | "design" | "runs",
  changes: Partial<typeof workflow> = {},
  remove = async () => new Response(null, { status: 204 }),
) {
  const target = { ...workflow, ...changes };
  const currentSession = target.archived ? { ...session, workspaceId: "archive" } : session;
  const deletes: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (init?.method === "DELETE") {
      deletes.push(url);
      return remove();
    }
    if (url.includes("/workflows?")) return Response.json([target]);
    if (url.endsWith("/workflows/wf_1")) return Response.json(target);
    if (url.endsWith("/conversation")) return Response.json({ conversation_id: "c", branch_id: "b" });
    return Response.json([]);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(sidebarKey, [target, { workflow_id: "wf_2" }]);
  client.setQueryData(detailKey, target);
  const togglePin = vi.fn();
  const back = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <ModalHostProvider>
          {tab === "list" ? (
            <WorkflowsHomeView session={currentSession} pinnedWorkflowIds={["wf_1"]}
              onTogglePin={togglePin} onSelectWorkflow={vi.fn()} />
          ) : (
            <WorkflowDetailView session={currentSession} workflowId="wf_1" activeTab={tab}
              isPinned onTogglePin={togglePin} onBackToList={back} onSelectCitation={vi.fn()} />
          )}
        </ModalHostProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
  return { client, togglePin, back, deletes, target };
}

function deleteItem() {
  return screen.getByRole("menuitem", { name: "删除工作流" });
}

it("confirms the named workflow, cancels safely and deletes the exact revision once", async () => {
  let finish!: (response: Response) => void;
  const { client, togglePin, deletes } = mount("list", {}, () => new Promise(resolve => { finish = resolve; }));
  const otherUser = ["workflow", "tenant", "wf_1", "other"];
  client.setQueryData(otherUser, workflow);
  const runKey = ["workflow-run-detail", "tenant", "run_1", "user"];
  const tasksKey = ["workflow-run-approvals", "tenant", "run_1", "user", 1];
  client.setQueryData(runKey, { workflow_id: "wf_1" });
  client.setQueryData(tasksKey, [{ workflow_id: "wf_1" }]);
  const more = await screen.findByRole("button", { name: "更多工作流操作" });
  fireEvent.click(more);
  expect(screen.getByRole("menuitem", { name: /重命名/ })).toBeEnabled();
  expect(screen.getByRole("menuitem", { name: /归档/ })).toBeEnabled();
  fireEvent.click(deleteItem());
  const dialog = screen.getByRole("alertdialog");
  expect(dialog).toHaveTextContent(/采购周报.*版本.*定时.*接入配置.*运行记录.*无法恢复.*归档/);
  fireEvent.click(within(dialog).getByText("取消"));
  expect(deletes).toEqual([]);
  expect(togglePin).not.toHaveBeenCalled();

  fireEvent.click(await screen.findByRole("button", { name: "更多工作流操作" }));
  fireEvent.click(deleteItem());
  fireEvent.click(screen.getByRole("button", { name: "永久删除" }));
  await waitFor(() => expect(more).toBeDisabled());
  expect(screen.getByRole("status")).toHaveTextContent("正在删除");
  expect(deletes).toEqual(["/api/v1/workflows/wf_1?expected_updated_at=2026-12-30T12%3A34%3A56.123456%2B08%3A00"]);
  finish(new Response(null, { status: 204 }));
  await waitFor(() => expect(screen.queryByText("采购周报")).toBeNull());
  expect(togglePin).toHaveBeenCalledWith("wf_1");
  expect(client.getQueryData(sidebarKey)).toEqual([{ workflow_id: "wf_2" }]);
  expect(client.getQueryData(detailKey)).toBeUndefined();
  expect(client.getQueryData(runKey)).toBeUndefined();
  expect(client.getQueryData(tasksKey)).toBeUndefined();
  expect(client.getQueryData(otherUser)).toEqual(workflow);
});

it("keeps archived workflows pinned and shows a conflict when deletion fails", async () => {
  const reason = "工作流仍被其他工作流引用";
  const { client, togglePin, target, deletes } = mount("list", { archived: true },
    async () => Response.json({ detail: reason }, { status: 409 }));
  fireEvent.click(await screen.findByRole("tab", { name: /已归档.*1/ }));
  fireEvent.click(screen.getByRole("button", { name: "更多工作流操作" }));
  fireEvent.click(deleteItem());
  target.name = "新版采购周报";
  target.updated_at = "2026-12-31T00:00:00Z";
  await act(async () => client.refetchQueries({ type: "active" }));
  await screen.findByText("新版采购周报");
  expect(screen.getByRole("alertdialog")).not.toHaveTextContent("新版采购周报");
  fireEvent.click(screen.getByRole("button", { name: "永久删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(reason);
  expect(new URL(deletes[0], location.href).searchParams.get("expected_updated_at")).toBe(workflow.updated_at);
  expect(screen.getByText("新版采购周报")).toBeInTheDocument();
  expect(togglePin).not.toHaveBeenCalled();
});

it.each(["list", "design"] as const)("does not grant deletion to an editor on %s", async tab => {
  mount(tab, { can_delete: false });
  fireEvent.click(tab === "list"
    ? await screen.findByRole("button", { name: "更多工作流操作" })
    : await screen.findByTestId("workflow-publish-menu-btn"));
  expect(screen.getByRole("menu")).toHaveTextContent("归档");
  expect(screen.queryByRole("menuitem", { name: "删除工作流" })).toBeNull();
});

it("returns to the list after deleting an archived workflow from the canvas", async () => {
  const { togglePin, back, deletes } = mount("design", { archived: true, can_edit: false });
  fireEvent.click(await screen.findByTestId("workflow-publish-menu-btn"));
  fireEvent.click(deleteItem());
  expect(back).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "永久删除" }));
  await waitFor(() => expect(back).toHaveBeenCalledOnce());
  await waitFor(() => expect(screen.queryByTestId("workflow-detail-view")).toBeNull());
  const calls = vi.mocked(fetch).mock.calls;
  const afterDelete = calls.slice(calls.findIndex(([, init]) => init?.method === "DELETE") + 1);
  expect(afterDelete.some(([url]) => String(url).endsWith("/workflows/wf_1"))).toBe(false);
  expect(togglePin).toHaveBeenCalledOnce();
  expect(deletes).toHaveLength(1);
});

it.each([
  [403, "Forbidden", "无权删除"],
  [404, "Not Found", "工作流不存在"],
  [422, "工作流更新时间无效", "工作流更新时间无效"],
] as const)("keeps the run history open after a %s response", async (status, detail, expected) => {
  const { back, togglePin } = mount("runs", {}, async () => Response.json({ detail }, { status }));
  fireEvent.click(await screen.findByTestId("workflow-publish-menu-btn"));
  fireEvent.click(deleteItem());
  fireEvent.click(screen.getByRole("button", { name: "永久删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(expected);
  expect(back).not.toHaveBeenCalled();
  expect(togglePin).not.toHaveBeenCalled();
});

it("blocks deletion while a canvas edit is unsaved", async () => {
  mount("design");
  fireEvent.click(await screen.findByTestId("workflow-add-node-btn"));
  fireEvent.click(await screen.findByTestId("workflow-add-step-condition"));
  fireEvent.click(screen.getByTestId("workflow-placement-overlay"), { clientX: 520, clientY: 300 });
  fireEvent.click(screen.getByTestId("workflow-publish-menu-btn"));
  expect(deleteItem()).toBeDisabled();
});
