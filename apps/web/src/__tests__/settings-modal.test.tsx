import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider, useModalHost } from "@/components/modal/ModalHost";
import { SettingsModal } from "@/features/settings/SettingsModal";
import type { AuthSession, MemoryItem } from "@/lib/api";
import { DEFAULT_USER_SETTINGS, loadUserSettings, type UserSettings } from "@/lib/settings";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "dev@deep-agent.local",
  displayName: "Dev",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

function Harness({ onSettingsChange }: { onSettingsChange: (next: UserSettings) => void }) {
  const modal = useModalHost();
  return (
    <button
      type="button"
      onClick={() => void modal.open(SettingsModal, { session: SESSION, onSettingsChange })}
    >
      打开设置
    </button>
  );
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("SettingsModal defaults and embedded Long-Term Memory", () => {
  it("persists default settings, resets to defaults, and manages long-term memories in the second tab", async () => {
    const user = userEvent.setup();
    const onSettingsChange = vi.fn();
    let store: MemoryItem[] = [
      {
        memory_id: "mem_1",
        scope: "global",
        kind: "preference",
        memory_key: "PREF_LANG",
        content: "默认使用简洁中文回复",
        version: 1,
        status: "active",
        confidence: 1,
        project_id: null,
        source_conversation_id: null,
        source_branch_id: null,
        source_archive_id: null,
        source_file_ids: [],
        expires_at: null,
        created_at: "2026-12-13T10:00:00Z",
        updated_at: "2026-12-13T10:00:00Z",
      },
    ];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (method === "GET" && url.startsWith("/api/v1/memories")) {
          return new Response(JSON.stringify(store), { status: 200 });
        }
        if (method === "DELETE" && url.includes("/api/v1/memories/mem_1")) {
          store = [];
          return new Response(null, { status: 204 });
        }
        return new Response("Not Found", { status: 404 });
      }),
    );

    render(
      <ModalHostProvider>
        <Harness onSettingsChange={onSettingsChange} />
      </ModalHostProvider>,
    );

    await user.click(screen.getByRole("button", { name: "打开设置" }));
    const settingsModal = screen.getByTestId("settings-modal");
    expect(settingsModal).toBeInTheDocument();
    // Modal locks a consistent fixed height so switching tabs never causes layout jumps
    expect(settingsModal.className).toContain("h-[min(74dvh,600px)]");

    // Default tab is 默认设置.
    const memorySwitch = screen.getByRole("switch", { name: "新对话默认开启长期记忆" });
    expect(memorySwitch).toHaveAttribute("aria-checked", "true");

    await user.click(memorySwitch);
    expect(memorySwitch).toHaveAttribute("aria-checked", "false");
    expect(loadUserSettings().defaultGlobalMemory).toBe(false);
    expect(onSettingsChange).toHaveBeenLastCalledWith({
      defaultGlobalMemory: false,
      defaultPermissionMode: "ask",
    });

    await user.click(screen.getByRole("button", { name: "允许" }));
    expect(loadUserSettings().defaultPermissionMode).toBe("allow");

    // Reset button restores DEFAULT_USER_SETTINGS.
    await user.click(screen.getByRole("button", { name: "恢复默认设置" }));
    expect(loadUserSettings()).toEqual(DEFAULT_USER_SETTINGS);
    expect(memorySwitch).toHaveAttribute("aria-checked", "true");

    // Switch to 记忆 tab inside Settings.
    await user.click(screen.getByRole("tab", { name: "记忆" }));
    await waitFor(() => expect(screen.getByText("默认使用简洁中文回复")).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "删除记忆" }));
    await waitFor(() => expect(screen.getByText("暂无记忆")).toBeInTheDocument());
  });
});
