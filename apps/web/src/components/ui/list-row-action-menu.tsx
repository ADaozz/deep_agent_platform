"use client";

import { Archive, ArchiveRestore, MoreHorizontal, Pencil, Pin, PinOff } from "lucide-react";
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

const MENU_WIDTH = 192;
const MENU_ESTIMATED_HEIGHT = 156;

export interface ListRowCustomAction {
  id: string;
  label: string;
  icon: React.ReactNode;
  danger?: boolean;
  disabled?: boolean;
  onSelect: () => void;
}

export interface ListRowActionMenuProps {
  itemId: string;
  itemName: string;
  itemLabel: string;
  isPinned?: boolean;
  isArchived?: boolean;
  disabled?: boolean;
  onTogglePin?: () => void;
  onStartRename?: () => void;
  onToggleArchive?: () => void;
  customActions?: ListRowCustomAction[];
  onMenuOpenChange?: (open: boolean) => void;
}

/**
 * Unified Pin + More (...) row actions matching SidebarConversationItem's exact
 * icon layout, hover reveal, keyboard shortcuts (P / R / A / Esc), and portal popover.
 */
export function ListRowActionMenu({
  itemId,
  itemName,
  itemLabel,
  isPinned = false,
  isArchived = false,
  disabled = false,
  onTogglePin,
  onStartRename,
  onToggleArchive,
  customActions,
  onMenuOpenChange,
}: ListRowActionMenuProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPos, setMenuPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });
  const moreBtnRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const setOpen = useCallback(
    (next: boolean) => {
      setMenuOpen(next);
      onMenuOpenChange?.(next);
    },
    [onMenuOpenChange],
  );

  const computeMenuPosition = useCallback(() => {
    const anchor = moreBtnRef.current;
    if (!anchor || typeof window === "undefined") return;
    const rect = anchor.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = rect.right - MENU_WIDTH + 12;
    if (left + MENU_WIDTH > vw - 8) left = vw - MENU_WIDTH - 8;
    if (left < 8) left = 8;
    let top = rect.bottom + 6;
    const estHeight = MENU_ESTIMATED_HEIGHT + (customActions?.length ?? 0) * 40;
    if (top + estHeight > vh - 8) {
      top = Math.max(8, rect.top - estHeight - 6);
    }
    setMenuPos({ top, left });
  }, [customActions?.length]);

  useLayoutEffect(() => {
    if (!menuOpen) return;
    computeMenuPosition();
  }, [menuOpen, computeMenuPosition]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (menuRef.current?.contains(target) || moreBtnRef.current?.contains(target)) {
        return;
      }
      setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        return;
      }
      const lower = e.key.toLowerCase();
      if (lower === "p" && !isArchived && onTogglePin) {
        e.preventDefault();
        setOpen(false);
        onTogglePin();
      } else if (lower === "r" && onStartRename) {
        e.preventDefault();
        setOpen(false);
        onStartRename();
      } else if (lower === "a" && onToggleArchive) {
        e.preventDefault();
        setOpen(false);
        onToggleArchive();
      }
    };
    const onViewportChange = () => computeMenuPosition();
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onViewportChange);
    window.addEventListener("scroll", onViewportChange, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onViewportChange);
      window.removeEventListener("scroll", onViewportChange, true);
    };
  }, [menuOpen, setOpen, computeMenuPosition, isArchived, onTogglePin, onStartRename, onToggleArchive]);

  return (
    <div
      className="flex shrink-0 items-center justify-end gap-0.5"
      data-testid={`list-row-actions-${itemId}`}
      onClick={(e) => e.stopPropagation()}
    >
      {!isArchived && onTogglePin && (
        <button
          type="button"
          aria-label={isPinned ? `取消置顶 ${itemName}` : `置顶 ${itemName}`}
          title={isPinned ? "取消置顶 (P)" : "置顶 (P)"}
          disabled={disabled}
          onClick={(e) => {
            e.stopPropagation();
            onTogglePin();
          }}
          className={`inline-flex h-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-all hover:bg-neutral-300/60 hover:text-foreground disabled:opacity-40 dark:hover:bg-neutral-700/70 ${
            isPinned
              ? "w-6 opacity-80 text-foreground/80"
              : menuOpen
                ? "w-6 opacity-100"
                : "w-0 overflow-hidden opacity-0 group-hover/row:w-6 group-hover/row:opacity-100 focus-visible:w-6 focus-visible:opacity-100 [@media(hover:none)]:w-6 [@media(hover:none)]:opacity-80"
          }`}
        >
          <Pin className={`size-3.5 ${isPinned ? "fill-current" : ""}`} />
        </button>
      )}

      <button
        ref={moreBtnRef}
        type="button"
        aria-label={`更多${itemLabel}操作`}
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        title="更多操作"
        disabled={disabled}
        onClick={(e) => {
          e.stopPropagation();
          if (menuOpen) {
            setOpen(false);
          } else {
            computeMenuPosition();
            setOpen(true);
          }
        }}
        className={`inline-flex h-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-all hover:bg-neutral-300/60 hover:text-foreground disabled:opacity-40 dark:hover:bg-neutral-700/70 ${
          menuOpen
            ? "w-6 opacity-100 text-foreground"
            : "w-0 overflow-hidden opacity-0 group-hover/row:w-6 group-hover/row:opacity-100 focus-visible:w-6 focus-visible:opacity-100 [@media(hover:none)]:w-6 [@media(hover:none)]:opacity-80"
        }`}
      >
        <MoreHorizontal className="size-3.5" />
      </button>

      {menuOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label={`${itemLabel}操作菜单`}
            data-testid={`list-row-menu-${itemId}`}
            style={{ top: menuPos.top, left: menuPos.left, width: MENU_WIDTH }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[120] rounded-2xl border border-border/80 bg-popover p-1.5 text-popover-foreground shadow-xl"
          >
            {!isArchived && onTogglePin && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  moreBtnRef.current?.blur();
                  onTogglePin();
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
              >
                {isPinned ? <PinOff className="size-4 shrink-0" /> : <Pin className="size-4 shrink-0" />}
                <span className="flex-1">{isPinned ? "取消置顶" : "置顶"}</span>
                <span className="text-xs text-muted-foreground">P</span>
              </button>
            )}

            {onStartRename && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  moreBtnRef.current?.blur();
                  onStartRename();
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
              >
                <Pencil className="size-4 shrink-0" />
                <span className="flex-1">重命名</span>
                <span className="text-xs text-muted-foreground">R</span>
              </button>
            )}

            {onToggleArchive && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  moreBtnRef.current?.blur();
                  onToggleArchive();
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
              >
                {isArchived ? (
                  <ArchiveRestore className="size-4 shrink-0" />
                ) : (
                  <Archive className="size-4 shrink-0" />
                )}
                <span className="flex-1">{isArchived ? "取消归档" : "归档"}</span>
                <span className="text-xs text-muted-foreground">A</span>
              </button>
            )}

            {customActions?.map((act) => (
              <button
                key={act.id}
                type="button"
                role="menuitem"
                disabled={act.disabled}
                onClick={() => {
                  setOpen(false);
                  moreBtnRef.current?.blur();
                  act.onSelect();
                }}
                className={`flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                  act.danger
                    ? "text-destructive hover:bg-destructive/10"
                    : "hover:bg-accent hover:text-accent-foreground"
                }`}
              >
                <span className="shrink-0">{act.icon}</span>
                <span className="flex-1">{act.label}</span>
              </button>
            ))}
          </div>,
          document.body,
        )}
    </div>
  );
}
