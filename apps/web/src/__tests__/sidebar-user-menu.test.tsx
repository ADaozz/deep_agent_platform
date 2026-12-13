import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { SidebarUserMenu } from "@/components/chat/SidebarUserMenu";
import type { AuthSession } from "@/lib/api";

const MOCK_SESSION: AuthSession = {
  token: "tok_test",
  principalId: "user_1",
  email: "alice@example.com",
  displayName: "Workspace User",
  tenantId: "tenant_1",
  workspaceId: "ws_1",
};

describe("SidebarUserMenu", () => {
  it("renders ChatGPT-style footer pill without paid/membership items and opens upward popover + account submenu", async () => {
    const user = userEvent.setup();
    const onOpenSettings = vi.fn();
    const onOpenAbout = vi.fn();
    const onLogout = vi.fn();

    render(
      <SidebarUserMenu
        session={MOCK_SESSION}
        onOpenSettings={onOpenSettings}
        onOpenAbout={onOpenAbout}
        onLogout={onLogout}
      />,
    );

    const trigger = screen.getByTestId("sidebar-user-trigger");
    expect(trigger).toHaveTextContent("WU");
    expect(trigger).toHaveTextContent("Workspace User");
    expect(trigger).toHaveTextContent("个人空间");
    expect(trigger).not.toHaveTextContent("Plus");
    expect(trigger).not.toHaveTextContent("Rare UI");

    await user.click(trigger);

    const menu = screen.getByTestId("sidebar-user-menu");
    expect(menu).toBeInTheDocument();
    expect(menu).not.toHaveTextContent("升级订阅套餐");
    expect(screen.getByRole("menuitem", { name: "个性化" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "设置" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "关于平台" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "退出登录" })).toBeInTheDocument();

    // Open account submenu
    await user.click(screen.getByRole("menuitem", { name: /Workspace User/ }));
    const submenu = screen.getByTestId("sidebar-account-submenu");
    expect(submenu).toHaveTextContent("alice@example.com");
    expect(submenu).toHaveTextContent("个人账户");

    // Click 个性化 -> memory tab
    await user.click(screen.getByRole("menuitem", { name: "个性化" }));
    expect(onOpenSettings).toHaveBeenCalledWith("memory");
    expect(screen.queryByTestId("sidebar-user-menu")).not.toBeInTheDocument();

    // Reopen and click 设置 -> defaults tab
    await user.click(trigger);
    await user.click(screen.getByRole("menuitem", { name: "设置" }));
    expect(onOpenSettings).toHaveBeenCalledWith("defaults");

    // Reopen and click 关于平台
    await user.click(trigger);
    await user.click(screen.getByRole("menuitem", { name: "关于平台" }));
    expect(onOpenAbout).toHaveBeenCalledTimes(1);

    // Reopen and press Escape
    await user.click(trigger);
    expect(screen.getByTestId("sidebar-user-menu")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("sidebar-user-menu")).not.toBeInTheDocument();
  });
});
