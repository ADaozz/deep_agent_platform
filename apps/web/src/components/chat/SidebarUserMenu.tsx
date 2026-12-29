"use client";

import {
  Building2,
  Check,
  ChevronRight,
  CircleUserRound,
  LifeBuoy,
  LogOut,
  Plus,
  Settings,
  SlidersHorizontal,
  UserRound,
} from "lucide-react";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { UserAvatar } from "@/components/ui/user-avatar";
import type { SettingsTab } from "@/features/settings/SettingsModal";
import type { AuthSession, TenantSpace } from "@/lib/api";

export interface SidebarUserMenuProps {
  session: AuthSession | null;
  collapsed?: boolean;
  spaceLabel?: string;
  isOrgSpace?: boolean;
  onSwitchSpace?: (space: TenantSpace) => void;
  onCreateSpace?: (name: string) => Promise<void> | void;
  onOpenProfile?: () => void;
  onOpenScopeManagement?: () => void;
  onOpenSettings: (tab?: SettingsTab) => void;
  onOpenAbout: () => void;
  onLogout?: () => void;
}

function isPersonalTenantSpace(space: TenantSpace, index: number): boolean {
  if (typeof space.is_personal === "boolean") return space.is_personal;
  return index === 0 && (space.tenant_slug.startsWith("ws-") || space.tenant_name.endsWith("Workspace"));
}

function formatSpaceDisplayName(space: TenantSpace, index: number): string {
  if (isPersonalTenantSpace(space, index)) {
    return "个人空间";
  }
  return space.tenant_name || "工作空间";
}

export function SidebarUserMenu({
  session,
  collapsed = false,
  spaceLabel,
  isOrgSpace,
  onSwitchSpace,
  onCreateSpace,
  onOpenProfile,
  onOpenScopeManagement,
  onOpenSettings,
  onOpenAbout,
  onLogout,
}: SidebarUserMenuProps) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [open, setOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [creatingOrg, setCreatingOrg] = useState(false);
  const [newOrgName, setNewOrgName] = useState("");
  const [busyCreate, setBusyCreate] = useState(false);
  const [anchorRect, setAnchorRect] = useState<DOMRect | null>(null);
  const [narrowViewport, setNarrowViewport] = useState(false);

  const spaces = session?.spaces ?? [];
  const activeSpaceIndex = spaces.findIndex((s) => s.tenant_id === session?.tenantId);
  const resolvedSpaceLabel =
    spaceLabel ??
    (activeSpaceIndex >= 0
      ? formatSpaceDisplayName(spaces[activeSpaceIndex], activeSpaceIndex)
      : "个人空间");

  const displayName = session?.displayName ?? "正在连接...";
  const avatarName = session?.displayName ?? "U";
  const email = session?.email ?? "未连接邮箱";

  const closeAll = useCallback(() => {
    setOpen(false);
    setAccountOpen(false);
    setCreatingOrg(false);
    setNewOrgName("");
  }, []);

  const syncPosition = useCallback(() => {
    if (!triggerRef.current) return;
    setAnchorRect(triggerRef.current.getBoundingClientRect());
    setNarrowViewport(window.innerWidth < 640);
  }, []);

  const toggleMenu = useCallback(() => {
    if (open) {
      closeAll();
      return;
    }
    syncPosition();
    setOpen(true);
  }, [open, closeAll, syncPosition]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target)) return;
      if (menuRef.current?.contains(target)) return;
      closeAll();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        closeAll();
        triggerRef.current?.focus();
      }
    };
    const onResize = () => syncPosition();
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, [open, closeAll, syncPosition]);

  const handleCreateOrg = async () => {
    const trimmed = newOrgName.trim();
    if (!trimmed || !onCreateSpace || busyCreate) return;
    setBusyCreate(true);
    try {
      await onCreateSpace(trimmed);
      closeAll();
    } finally {
      setBusyCreate(false);
    }
  };

  const popoverStyle: React.CSSProperties | undefined = anchorRect
    ? {
        position: "fixed",
        left: Math.max(8, anchorRect.left),
        bottom: Math.max(8, window.innerHeight - anchorRect.top + 8),
        width: Math.max(244, anchorRect.width),
      }
    : undefined;

  const renderedSpaces: TenantSpace[] =
    spaces.length > 0
      ? spaces
      : session
        ? [
            {
              tenant_id: session.tenantId,
              role: session.role || "org_admin",
              tenant_name: "个人账户",
              tenant_slug: "ws-personal",
              workspace_id: session.workspaceId,
            },
          ]
        : [];

  const accountSubmenuCard = (
    <div
      role="menu"
      aria-label="账户与空间"
      data-testid="sidebar-account-submenu"
      className="w-64 rounded-2xl border border-neutral-200/90 bg-white p-1.5 text-neutral-800 shadow-[0_12px_36px_rgba(0,0,0,0.14)] dark:border-neutral-700/70 dark:bg-[#232323] dark:text-neutral-100 dark:shadow-[0_14px_40px_rgba(0,0,0,0.55)]"
    >
      <div className="flex items-center gap-2.5 px-2.5 py-2 text-xs text-neutral-500 dark:text-neutral-400">
        <CircleUserRound className="size-4 shrink-0" />
        <span className="truncate">{email}</span>
      </div>

      <div className="max-h-56 space-y-0.5 overflow-y-auto">
        {renderedSpaces.map((sp, idx) => {
          const isCurrent = sp.tenant_id === session?.tenantId;
          const isPersonal = isPersonalTenantSpace(sp, idx);
          const label = isPersonal ? "个人账户" : sp.tenant_name;
          return (
            <button
              key={sp.tenant_id}
              type="button"
              role="menuitemradio"
              aria-checked={isCurrent}
              data-testid={`space-option-${sp.tenant_id}`}
              onClick={() => {
                if (!isCurrent && onSwitchSpace) {
                  onSwitchSpace(sp);
                }
                closeAll();
              }}
              className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors ${
                isCurrent
                  ? "bg-neutral-100/90 text-neutral-900 dark:bg-white/10 dark:text-neutral-100"
                  : "text-neutral-700 hover:bg-neutral-100/70 dark:text-neutral-200 dark:hover:bg-white/10"
              }`}
            >
              {isPersonal ? (
                <UserAvatar
                  name={avatarName}
                  principalId={session?.principalId}
                  isCurrentUser
                  size="xs"
                />
              ) : (
                <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-neutral-700 text-white dark:bg-neutral-600">
                  <Building2 className="size-3.5" />
                </span>
              )}
              <span className="min-w-0 flex-1 truncate font-medium">{label}</span>
              {isCurrent && <Check className="size-4 shrink-0 text-neutral-600 dark:text-neutral-200" />}
            </button>
          );
        })}
      </div>

      {onCreateSpace && (
        <>
          <div className="my-1.5 border-t border-neutral-200/80 dark:border-white/10" />
          {!creatingOrg ? (
            <button
              type="button"
              role="menuitem"
              onClick={() => setCreatingOrg(true)}
              className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] text-neutral-700 transition-colors hover:bg-neutral-100 dark:text-neutral-200 dark:hover:bg-white/10"
            >
              <Plus className="size-4 shrink-0" />
              <span>新建组织空间</span>
            </button>
          ) : (
            <form
              className="flex items-center gap-1.5 px-1 py-1"
              onSubmit={(e) => {
                e.preventDefault();
                void handleCreateOrg();
              }}
            >
              <input
                type="text"
                autoFocus
                value={newOrgName}
                onChange={(e) => setNewOrgName(e.target.value)}
                placeholder="输入组织名称"
                className="min-w-0 flex-1 rounded-lg border border-neutral-300 bg-transparent px-2 py-1 text-xs outline-none focus:border-neutral-500 dark:border-neutral-600"
              />
              <button
                type="submit"
                disabled={!newOrgName.trim() || busyCreate}
                className="rounded-lg bg-neutral-900 px-2.5 py-1 text-xs font-medium text-white disabled:opacity-40 dark:bg-neutral-100 dark:text-neutral-900"
              >
                创建
              </button>
            </form>
          )}
        </>
      )}
    </div>
  );

  const menuContent =
    open && popoverStyle ? (
      <div
        ref={menuRef}
        role="menu"
        aria-label="用户与设置菜单"
        data-testid="sidebar-user-menu"
        style={popoverStyle}
        className="z-[80] rounded-2xl border border-neutral-200/90 bg-white p-1.5 text-neutral-800 shadow-[0_12px_36px_rgba(0,0,0,0.14)] dark:border-neutral-700/70 dark:bg-[#232323] dark:text-neutral-100 dark:shadow-[0_14px_40px_rgba(0,0,0,0.55)]"
      >
        <div
          className="relative"
          onMouseEnter={() => {
            if (!narrowViewport) setAccountOpen(true);
          }}
          onMouseLeave={() => {
            if (!narrowViewport && !creatingOrg) setAccountOpen(false);
          }}
        >
          <button
            type="button"
            role="menuitem"
            aria-haspopup="menu"
            aria-expanded={accountOpen}
            onClick={() => setAccountOpen((prev) => (narrowViewport ? !prev : true))}
            className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors ${
              accountOpen
                ? "bg-neutral-100 dark:bg-white/10"
                : "hover:bg-neutral-100 dark:hover:bg-white/10"
            }`}
          >
            <UserAvatar
              name={avatarName}
              principalId={session?.principalId}
              isCurrentUser
              size="sm"
            />
            <span className="min-w-0 flex-1 leading-tight">
              <span className="block truncate text-[13px] font-medium text-neutral-900 dark:text-neutral-100">
                {displayName}
              </span>
              <span className="mt-0.5 block truncate text-[11px] text-neutral-500 dark:text-neutral-400">
                {resolvedSpaceLabel}
              </span>
            </span>
            <ChevronRight className="size-4 shrink-0 text-neutral-400" />
          </button>

          {accountOpen && !narrowViewport && (
            <div className="absolute left-full top-0 pl-2">{accountSubmenuCard}</div>
          )}
        </div>

        {accountOpen && narrowViewport && (
          <div className="mt-1">{accountSubmenuCard}</div>
        )}

        <div className="my-1.5 border-t border-neutral-200/80 dark:border-white/10" />

        <div className="space-y-0.5">
          {onOpenProfile && (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                closeAll();
                onOpenProfile();
              }}
              className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] text-neutral-800 transition-colors hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-white/10"
            >
              <UserRound className="size-4 shrink-0 text-neutral-500 dark:text-neutral-300" />
              <span>个人信息</span>
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              closeAll();
              onOpenSettings("memory");
            }}
            className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] text-neutral-800 transition-colors hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-white/10"
          >
            <SlidersHorizontal className="size-4 shrink-0 text-neutral-500 dark:text-neutral-300" />
            <span>个性化</span>
          </button>
          {onOpenScopeManagement && (
            <button
              type="button"
              role="menuitem"
              data-testid="sidebar-open-scope-management"
              onClick={() => {
                closeAll();
                onOpenScopeManagement();
              }}
              className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] text-neutral-800 transition-colors hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-white/10"
            >
              <Building2 className="size-4 shrink-0 text-neutral-500 dark:text-neutral-300" />
              <span>{isOrgSpace ? "组织与项目设置" : "空间与权限设置"}</span>
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              closeAll();
              onOpenSettings("defaults");
            }}
            className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] text-neutral-800 transition-colors hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-white/10"
          >
            <Settings className="size-4 shrink-0 text-neutral-500 dark:text-neutral-300" />
            <span>设置</span>
          </button>
        </div>

        <div className="my-1.5 border-t border-neutral-200/80 dark:border-white/10" />

        <div className="space-y-0.5">
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              closeAll();
              onOpenAbout();
            }}
            className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] text-neutral-800 transition-colors hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-white/10"
          >
            <LifeBuoy className="size-4 shrink-0 text-neutral-500 dark:text-neutral-300" />
            <span>关于平台</span>
          </button>
          {onLogout && (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                closeAll();
                onLogout();
              }}
              className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] text-neutral-800 transition-colors hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-white/10"
            >
              <LogOut className="size-4 shrink-0 text-neutral-500 dark:text-neutral-300" />
              <span>退出登录</span>
            </button>
          )}
        </div>
      </div>
    ) : null;

  return (
    <div className={collapsed ? "flex justify-center px-1.5 pb-2 pt-1" : "px-2 pb-2 pt-1"}>
      <button
        ref={triggerRef}
        type="button"
        aria-label="账户与设置"
        title={collapsed ? `${displayName} · ${resolvedSpaceLabel}` : undefined}
        aria-haspopup="menu"
        aria-expanded={open}
        data-testid="sidebar-user-trigger"
        onClick={toggleMenu}
        className={`flex items-center rounded-xl transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 ${
          collapsed ? "size-10 justify-center p-0" : "w-full gap-2.5 px-2.5 py-2 text-left"
        } ${
          open
            ? "bg-neutral-200/80 dark:bg-neutral-800/90"
            : "hover:bg-neutral-200/60 dark:hover:bg-neutral-800/75"
        }`}
      >
        <UserAvatar
          name={avatarName}
          principalId={session?.principalId}
          isCurrentUser
          size="md"
        />
        {!collapsed && (
          <span className="min-w-0 flex-1 leading-tight">
            <span className="block truncate text-[13px] font-medium text-neutral-900 dark:text-neutral-100">
              {displayName}
            </span>
            <span className="mt-0.5 block truncate text-[11px] text-neutral-500 dark:text-neutral-400">
              {resolvedSpaceLabel}
            </span>
          </span>
        )}
      </button>
      {typeof document !== "undefined" && menuContent ? createPortal(menuContent, document.body) : null}
    </div>
  );
}
