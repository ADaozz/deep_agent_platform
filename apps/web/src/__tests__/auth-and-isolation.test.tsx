import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams("next=/library"),
}));

import { AuthScreen, sanitizeNextPath } from "@/features/auth/AuthScreen";
import { AUTH_EXPIRED_EVENT, type AuthSession, clearStoredAuthToken, getStoredAuthToken } from "@/lib/api";
import { request } from "@/lib/api/transport";
import { useWorkspaceStore } from "@/lib/store";
import { ThemeProvider } from "@/lib/theme";

const SESSION_A: AuthSession = {
  token: "tok_a",
  principalId: "usr_a",
  email: "alice@example.com",
  displayName: "Alice",
  tenantId: "ten_a",
  workspaceId: "ws_a",
};

const SESSION_B: AuthSession = {
  token: "tok_b",
  principalId: "usr_b",
  email: "bob@example.com",
  displayName: "Bob",
  tenantId: "ten_b",
  workspaceId: "ws_b",
};

afterEach(() => {
  vi.restoreAllMocks();
  replaceMock.mockReset();
  clearStoredAuthToken();
  useWorkspaceStore.getState().clearSession();
});

describe("AuthScreen & Tenant Isolation Store/Transport Guards", () => {
  it("sanitizes unsafe next redirect URLs", () => {
    expect(sanitizeNextPath("/library")).toBe("/library");
    expect(sanitizeNextPath("//evil.com")).toBe("/chat/new");
    expect(sanitizeNextPath("https://evil.com")).toBe("/chat/new");
    expect(sanitizeNextPath("/login")).toBe("/chat/new");
    expect(sanitizeNextPath(null)).toBe("/chat/new");
  });

  it("registers a new user, keeps token in memory (never localStorage), hydrates session, and redirects to next path", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        return new Response(JSON.stringify({ detail: "Missing refresh token" }), {
          status: 401,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.endsWith("/api/v1/auth/register")) {
        return new Response(JSON.stringify({ access_token: "jwt_new_user", token_type: "bearer" }), {
          status: 201,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.endsWith("/api/v1/me")) {
        return new Response(
          JSON.stringify({
            principal_id: "usr_new",
            email: "new@example.com",
            display_name: "New User",
            memberships: [
              {
                tenant_id: "ten_new",
                role: "org_owner",
                tenant_name: "New User 的个人空间",
                tenant_slug: "ws-new",
                is_personal: true,
                workspace_id: "ws_new",
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("", { status: 404 });
    });

    render(
      <ThemeProvider>
        <AuthScreen />
      </ThemeProvider>,
    );

    // Toggle dark/light theme on login page
    const themeToggle = await screen.findByTestId("auth-theme-toggle");
    const initialDark = document.documentElement.classList.contains("dark");
    fireEvent.click(themeToggle);
    expect(document.documentElement.classList.contains("dark")).toBe(!initialDark);

    fireEvent.click(screen.getByTestId("auth-tab-register"));
    fireEvent.change(screen.getByLabelText("显示名称"), { target: { value: "New User" } });
    fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: "new@example.com" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "StrongPass123!" } });
    fireEvent.click(screen.getByTestId("auth-submit-btn"));

    await waitFor(() => {
      expect(getStoredAuthToken()).toBeNull();
      expect(window.localStorage.getItem("dap.authToken")).toBeNull();
      expect(useWorkspaceStore.getState().session?.token).toBe("jwt_new_user");
      expect(useWorkspaceStore.getState().session?.tenantId).toBe("ten_new");
      expect(replaceMock).toHaveBeenCalledWith("/library");
    });
  });

  it("resets runs, conversation, attachments, and inspector state on tenant switch and logout", () => {
    const store = useWorkspaceStore.getState();
    store.setSession(SESSION_A);
    store.setActiveConversation("conv_a", "br_a");
    store.beginRun("br_a", "run_a");
    store.addAttachment({
      localId: "att_1",
      fileId: "fil_1",
      filename: "secret.pdf",
      contentType: "application/pdf",
      sizeBytes: 100,
      status: "ready",
    });

    // Switching to another tenant/user must clear all previous tenant state
    useWorkspaceStore.getState().setSession(SESSION_B);
    const afterSwitch = useWorkspaceStore.getState();
    expect(afterSwitch.session?.tenantId).toBe("ten_b");
    expect(afterSwitch.activeConversationId).toBeNull();
    expect(afterSwitch.activeBranchId).toBeNull();
    expect(Object.keys(afterSwitch.runs)).toHaveLength(0);
    expect(afterSwitch.attachments).toHaveLength(0);

    // Logout clears session completely
    useWorkspaceStore.getState().clearSession();
    expect(useWorkspaceStore.getState().session).toBeNull();
  });

  it("dispatches AUTH_EXPIRED_EVENT on HTTP 401 for authenticated requests", async () => {
    const onExpired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, onExpired);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Token expired" }), { status: 401 }),
    );

    await expect(
      request("/api/v1/me", { headers: { Authorization: "Bearer expired_tok" } }),
    ).rejects.toThrow(/Token expired/);
    expect(onExpired).toHaveBeenCalledTimes(1);

    window.removeEventListener(AUTH_EXPIRED_EVENT, onExpired);
  });
});
