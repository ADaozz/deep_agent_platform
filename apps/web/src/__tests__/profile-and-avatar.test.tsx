import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SidebarUserMenu } from "@/components/chat/SidebarUserMenu";
import { UserAvatar } from "@/components/ui/user-avatar";
import { ProfileModal } from "@/features/profile/ProfileModal";
import type { AuthSession } from "@/lib/api";
import { getTimeGreeting, getUserInitials, saveUserProfile } from "@/lib/profile";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_neo",
  email: "neo@example.com",
  displayName: "Workspace User",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("Global UserAvatar & ProfileModal", () => {
  it("produces consistent initials and time greetings", () => {
    expect(getUserInitials("Workspace User")).toBe("WU");
    expect(getUserInitials("Alice")).toBe("AL");
    expect(getUserInitials("张三")).toBe("张三");
    expect(getTimeGreeting(new Date("2026-12-14T09:00:00"))).toBe("上午好");
    expect(getTimeGreeting(new Date("2026-12-14T15:00:00"))).toBe("下午好");
    expect(getTimeGreeting(new Date("2026-12-14T20:00:00"))).toBe("晚上好");
  });

  it("syncs UserAvatar color reactively across instances for the current user", () => {
    render(
      <div>
        <UserAvatar name="Workspace User" principalId="usr_neo" isCurrentUser />
        <UserAvatar name="Workspace User" principalId="usr_neo" currentUserPrincipalId="usr_neo" />
      </div>,
    );
    const avatars = screen.getAllByText("WU");
    expect(avatars).toHaveLength(2);
    expect(avatars[0]).toHaveClass("bg-[#6366F1]");
    expect(avatars[1]).toHaveClass("bg-[#6366F1]");

    saveUserProfile("usr_neo", { avatarColor: "emerald" });
    return waitFor(() => {
      expect(avatars[0]).toHaveClass("bg-[#10b981]");
      expect(avatars[1]).toHaveClass("bg-[#10b981]");
    });
  });

  it("updates display name via PATCH /api/v1/me and shows personal credentials tab in ProfileModal", async () => {
    const onDisplayNameUpdated = vi.fn();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/me") && init?.method === "PATCH") {
        return new Response(
          JSON.stringify({ principal_id: "usr_neo", email: "neo@example.com", display_name: "Neo" }),
          { status: 200 },
        );
      }
      if (url.endsWith("/credentials")) {
        return new Response(
          JSON.stringify([
            {
              credential_id: "cred_personal",
              name: "My GitHub Token",
              credential_type: "api_key",
              scope: "personal",
              version: 1,
              is_revoked: false,
            },
            {
              credential_id: "cred_org",
              name: "Org Shared Key",
              credential_type: "api_key",
              scope: "organization",
              version: 1,
              is_revoked: false,
            },
          ]),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ProfileModal
          session={SESSION}
          onDisplayNameUpdated={onDisplayNameUpdated}
          resolve={vi.fn()}
          dismiss={vi.fn()}
        />
      </QueryClientProvider>,
    );

    const nameInput = screen.getByLabelText("显示名称") as HTMLInputElement;
    fireEvent.change(nameInput, { target: { value: "Neo" } });
    fireEvent.click(screen.getByRole("button", { name: "保存资料" }));

    await waitFor(() => {
      expect(onDisplayNameUpdated).toHaveBeenCalledWith("Neo");
    });

    // Switch to Personal Persistent Credentials tab
    fireEvent.click(screen.getByRole("tab", { name: "个人持久化凭证" }));
    await waitFor(() => {
      expect(screen.getByText("My GitHub Token")).toBeInTheDocument();
    });
    expect(screen.queryByText("Org Shared Key")).not.toBeInTheDocument();
  });

  it("opens profile modal from SidebarUserMenu", () => {
    const onOpenProfile = vi.fn();
    render(
      <SidebarUserMenu
        session={SESSION}
        onOpenProfile={onOpenProfile}
        onOpenSettings={vi.fn()}
        onOpenAbout={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByTestId("sidebar-user-trigger"));
    fireEvent.click(screen.getByRole("menuitem", { name: "个人信息" }));
    expect(onOpenProfile).toHaveBeenCalledTimes(1);
  });
});
