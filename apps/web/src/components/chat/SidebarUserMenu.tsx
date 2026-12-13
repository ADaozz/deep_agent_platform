"use client";

import {
  Check,
  ChevronRight,
  CircleUserRound,
  LifeBuoy,
  LogOut,
  Settings,
  SlidersHorizontal,
} from "lucide-react";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import type { SettingsTab } from "@/features/settings/SettingsModal";
import type { AuthSession } from "@/lib/api";

export interface SidebarUserMenuProps {
  session: AuthSession | null;
  spaceLabel?: string;
  onOpenSettings: (tab?: SettingsTab) => void;
  onOpenAbout: () => void;
  onLogout?: () => void;
}

function getInitials(displayName: string): string {
  const cleaned = displayName.trim();
  if (!cleaned) return "U";
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0] ?? ""}${parts[1][0] ?? ""}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

export function SidebarUserMenu({
  session,
  spaceLabel = "个人空间",
  onOpenSettings,
  onOpenAbout,
  onLogout,
}: SidebarUserMenuProps) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [open, setOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [anchorRect, setAnchorRect] = useState<DOMRect | null>(null);
  const [narrowViewport, setNarrowViewport] = useState(false);

  const displayName = session?.displayName ?? "正在连接...";
  const initials = getInitials(session?.displayName ?? "U");
  const email = session?.email ?? "未连接邮箱";

  const closeAll = useCallback(() => {
    setOpen(false);
    setAccountOpen(false);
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

  const popoverStyle: React.CSSProperties | undefined = anchorRect
    ? {
        position: "fixed",
        left: Math.max(8, anchorRect.left),
        bottom: Math.max(8, window.innerHeight - anchorRect.top + 8),
        width: Math.max(244, anchorRect.width),
      }
    : undefined;

  const accountSubmenuCard = (
    <div
      role="menu"
      aria-label="账户与空间"
      data-testid="sidebar-account-submenu"
      className="w-60 rounded-2xl border border-neutral-200/90 bg-white p-1.5 text-neutral-800 shadow-[0_12px_36px_rgba(0,0,0,0.14)] dark:border-neutral-700/70 dark:bg-[#232323] dark:text-neutral-100 dark:shadow-[0_14px_40px_rgba(0,0,0,0.55)]"
    >
      <div className="flex items-center gap-2.5 px-2.5 py-2 text-xs text-neutral-500 dark:text-neutral-400">
        <CircleUserRound className="size-4 shrink-0" />
        <span className="truncate">{email}</span>
      </div>
      <div
        role="menuitemradio"
        aria-checked="true"
        className="flex items-center gap-2.5 rounded-xl bg-neutral-100/90 px-2.5 py-2 text-sm text-neutral-900 dark:bg-white/10 dark:text-neutral-100"
      >
        <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-[#c24136] text-[10px] font-semibold text-white">
          {initials}
        </span>
        <span className="flex-1 truncate font-medium">个人账户</span>
        <Check className="size-4 shrink-0 text-neutral-600 dark:text-neutral-200" />
      </div>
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
            if (!narrowViewport) setAccountOpen(false);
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
            <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-[#c24136] text-[11px] font-semibold text-white">
              {initials}
            </span>
            <span className="min-w-0 flex-1 leading-tight">
              <span className="block truncate text-[13px] font-medium text-neutral-900 dark:text-neutral-100">
                {displayName}
              </span>
              <span className="mt-0.5 block truncate text-[11px] text-neutral-500 dark:text-neutral-400">
                {spaceLabel}
              </span>
            </span>
            <ChevronRight className="size-4 shrink-0 text-neutral-400" />
          </button>

          {accountOpen && !narrowViewport && (
            <div className="absolute left-full top-0 pl-2">{accountSubmenuCard}</div>
          )}
        </div>

        {accountOpen && narrowViewport && (
          <div className="mt-1 rounded-xl bg-neutral-100/70 p-2 text-xs dark:bg-white/5">
            <div className="flex items-center gap-2 text-neutral-500 dark:text-neutral-400">
              <CircleUserRound className="size-3.5 shrink-0" />
              <span className="truncate">{email}</span>
            </div>
            <div className="mt-1.5 flex items-center gap-2 font-medium text-neutral-800 dark:text-neutral-100">
              <span>个人账户</span>
              <Check className="ml-auto size-3.5" />
            </div>
          </div>
        )}

        <div className="my-1.5 border-t border-neutral-200/80 dark:border-white/10" />

        <div className="space-y-0.5">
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
    <div className="px-2 pb-2 pt-1">
      <button
        ref={triggerRef}
        type="button"
        aria-label="账户与设置"
        aria-haspopup="menu"
        aria-expanded={open}
        data-testid="sidebar-user-trigger"
        onClick={toggleMenu}
        className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 ${
          open
            ? "bg-neutral-200/80 dark:bg-neutral-800/90"
            : "hover:bg-neutral-200/60 dark:hover:bg-neutral-800/75"
        }`}
      >
        <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-[#c24136] text-xs font-semibold tracking-tight text-white">
          {initials}
        </span>
        <span className="min-w-0 flex-1 leading-tight">
          <span className="block truncate text-[13px] font-medium text-neutral-900 dark:text-neutral-100">
            {displayName}
          </span>
          <span className="mt-0.5 block truncate text-[11px] text-neutral-500 dark:text-neutral-400">
            {spaceLabel}
          </span>
        </span>
      </button>
      {typeof document !== "undefined" && menuContent ? createPortal(menuContent, document.body) : null}
    </div>
  );
}
