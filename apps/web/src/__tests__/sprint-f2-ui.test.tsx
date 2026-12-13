import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { AttachmentMenuButton } from "@/components/chat/AttachmentTray";
import { SidebarUserMenu } from "@/components/chat/SidebarUserMenu";
import type { AuthSession } from "@/lib/api";

if (typeof window !== "undefined" && typeof window.PointerEvent === "undefined") {
  (window as unknown as { PointerEvent: typeof MouseEvent }).PointerEvent = MouseEvent;
}

const MULTI_SPACE_SESSION: AuthSession = {
  token: "tok_test",
  principalId: "user_1",
  email: "alice@example.com",
  displayName: "Workspace User",
  tenantId: "ten_personal",
  workspaceId: "ws_personal",
  tenantName: "Workspace User Workspace",
  role: "org_admin",
  spaces: [
    {
      tenant_id: "ten_personal",
      role: "org_admin",
      tenant_name: "Workspace User Workspace",
      tenant_slug: "ws-personal",
      workspace_id: "ws_personal",
    },
    {
      tenant_id: "ten_org",
      role: "member",
      tenant_name: "Acme Eng Org",
      tenant_slug: "org-acme",
      workspace_id: "ws_org",
    },
  ],
};

describe("Sprint F2 UI: multi-space SidebarUserMenu & Switch toggles in + menu", () => {
  it("lists real personal and org spaces in account submenu and switches space cleanly", async () => {
    const user = userEvent.setup();
    const onSwitchSpace = vi.fn();
    render(
      <SidebarUserMenu
        session={MULTI_SPACE_SESSION}
        onSwitchSpace={onSwitchSpace}
        onOpenSettings={vi.fn()}
        onOpenAbout={vi.fn()}
      />,
    );

    await user.click(screen.getByTestId("sidebar-user-trigger"));
    await user.click(screen.getByRole("menuitem", { name: /Workspace User/ }));

    const submenu = screen.getByTestId("sidebar-account-submenu");
    expect(submenu).toHaveTextContent("个人账户");
    expect(submenu).toHaveTextContent("Acme Eng Org");

    fireEvent.click(screen.getByTestId("space-option-ten_org"));
    expect(onSwitchSpace).toHaveBeenCalledWith(MULTI_SPACE_SESSION.spaces![1]);
  });

  it("renders Switch toggles for 长期记忆 and 执行前审批 inside the + menu", async () => {
    const user = userEvent.setup();
    const onToggleMemory = vi.fn();
    const onTogglePermission = vi.fn();

    render(
      <AttachmentMenuButton
        onSelectLocalFiles={vi.fn()}
        onOpenLibrary={vi.fn()}
        globalMemoryEnabled={true}
        onToggleGlobalMemory={onToggleMemory}
        permissionMode="ask"
        onTogglePermissionMode={onTogglePermission}
      />,
    );

    await user.click(screen.getByRole("button", { name: "添加附件" }));
    const memSwitch = screen.getByRole("switch", { name: "长期记忆开关" });
    const permSwitch = screen.getByRole("switch", { name: "执行前审批开关" });
    expect(memSwitch).toHaveAttribute("aria-checked", "true");
    expect(permSwitch).toHaveAttribute("aria-checked", "true");

    await user.click(memSwitch);
    expect(onToggleMemory).toHaveBeenCalledWith(false);
    await user.click(permSwitch);
    expect(onTogglePermission).toHaveBeenCalledWith("allow");
  });
});
