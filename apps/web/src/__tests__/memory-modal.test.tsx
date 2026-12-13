import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider, useModalHost } from "@/components/modal/ModalHost";
import { MemoryModal } from "@/features/memory/MemoryModal";
import type { AuthSession, MemoryItem } from "@/lib/api";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_mem",
  email: "dev@deep-agent.local",
  displayName: "Dev",
  tenantId: "ten_mem",
  workspaceId: "ws_mem",
};

function Harness() {
  const modal = useModalHost();
  return (
    <button type="button" onClick={() => void modal.open(MemoryModal, { session: SESSION })}>
      打开记忆
    </button>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("MemoryModal programmatic management UI", () => {
  it("lists, adds, edits, and deletes memories through ModalHost", async () => {
    const user = userEvent.setup();
    let store: MemoryItem[] = [
      {
        memory_id: "mem_1",
        scope: "global",
        project_id: null,
        kind: "preference",
        memory_key: "PREF-01",
        content: "回答保持精炼中文",
        version: 1,
        status: "active",
        confidence: 1,
        source_conversation_id: null,
        source_branch_id: null,
        source_archive_id: null,
        source_file_ids: [],
        expires_at: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.startsWith("/api/v1/memories") && method === "GET") {
        return new Response(JSON.stringify(store), { status: 200, headers: { "content-type": "application/json" } });
      }
      if (url === "/api/v1/memories" && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        const created: MemoryItem = {
          memory_id: "mem_2",
          scope: "global",
          project_id: null,
          kind: body.kind,
          memory_key: body.memory_key,
          content: body.content,
          version: 1,
          status: "active",
          confidence: 1,
          source_conversation_id: null,
          source_branch_id: null,
          source_archive_id: null,
          source_file_ids: [],
          expires_at: null,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
        store = [created, ...store];
        return new Response(JSON.stringify({ ...created, outcome: "created" }), {
          status: 201,
          headers: { "content-type": "application/json" },
        });
      }
      if (url === "/api/v1/memories/mem_1" && method === "PATCH") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        store = store.map((m) => (m.memory_id === "mem_1" ? { ...m, content: body.content, version: 2 } : m));
        return new Response(JSON.stringify(store.find((m) => m.memory_id === "mem_1")), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url === "/api/v1/memories/mem_2" && method === "DELETE") {
        store = store.filter((m) => m.memory_id !== "mem_2");
        return new Response(null, { status: 204 });
      }
      return new Response("Not found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ModalHostProvider>
        <Harness />
      </ModalHostProvider>,
    );

    await user.click(screen.getByRole("button", { name: "打开记忆" }));
    expect(await screen.findByText("回答保持精炼中文")).toBeInTheDocument();

    // Add new memory
    await user.type(screen.getByPlaceholderText("标识（可选，如 C-01）"), "C-01");
    await user.type(screen.getByPlaceholderText("添加长期偏好、规范约束或历史决策"), "所有表启用 RLS");
    await user.click(screen.getByRole("button", { name: /添加/ }));
    expect(await screen.findByText("所有表启用 RLS")).toBeInTheDocument();

    // Edit existing memory
    const editButtons = screen.getAllByRole("button", { name: "编辑记忆" });
    await user.click(editButtons[1]);
    const textarea = screen.getByDisplayValue("回答保持精炼中文");
    await user.clear(textarea);
    await user.type(textarea, "回答优先用中文要点");
    await user.click(screen.getByRole("button", { name: "保存修改" }));
    expect(await screen.findByText("回答优先用中文要点")).toBeInTheDocument();
    expect(screen.getByText("v2")).toBeInTheDocument();

    // Delete added memory
    const delButtons = screen.getAllByRole("button", { name: "删除记忆" });
    await user.click(delButtons[0]);
    await waitFor(() => expect(screen.queryByText("所有表启用 RLS")).not.toBeInTheDocument());
  });
});
