"use client";

import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Archive,
  Check,
  ChevronRight,
  CircleAlert,
  Columns2,
  FileText,
  Folder,
  FolderMinus,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Plus,
  Trash2,
} from "lucide-react";
import type { ConversationItem, ProjectItem } from "@/lib/api";

export interface SidebarConversationItemProps {
  conversation: ConversationItem;
  isActive: boolean;
  isPinned: boolean;
  hasFailed: boolean;
  projects: ProjectItem[];
  onSelect: () => void;
  onTogglePin: (conversationId: string) => void;
  onRename: (conversationId: string, title: string) => Promise<void> | void;
  onMoveToProject: (conversationId: string, projectId: string | null) => Promise<void> | void;
  onArchive: (conversationId: string) => Promise<void> | void;
  onDelete: (conversationId: string) => Promise<void> | void;
  onCreateProject?: () => void;
  onViewDocuments?: (conversationId: string) => void;
  onOpenInSplit?: () => void;
}

const MENU_WIDTH = 192;
const MENU_ESTIMATED_HEIGHT = 268;
const SUBMENU_WIDTH = 188;

export function SidebarConversationItem({
  conversation,
  isActive,
  isPinned,
  hasFailed,
  projects,
  onSelect,
  onTogglePin,
  onRename,
  onMoveToProject,
  onArchive,
  onDelete,
  onCreateProject,
  onViewDocuments,
  onOpenInSplit,
}: SidebarConversationItemProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [projectSubmenuOpen, setProjectSubmenuOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [draftTitle, setDraftTitle] = useState(conversation.title);
  const [busy, setBusy] = useState(false);
  const [menuPos, setMenuPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });
  const [submenuPos, setSubmenuPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });

  const moreBtnRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const submenuRef = useRef<HTMLDivElement | null>(null);
  const moveRowRef = useRef<HTMLButtonElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const closeSubmenuTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearSubmenuTimer = useCallback(() => {
    if (closeSubmenuTimerRef.current) {
      clearTimeout(closeSubmenuTimerRef.current);
      closeSubmenuTimerRef.current = null;
    }
  }, []);

  const closeMenu = useCallback(() => {
    clearSubmenuTimer();
    setProjectSubmenuOpen(false);
    setMenuOpen(false);
  }, [clearSubmenuTimer]);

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
    if (top + MENU_ESTIMATED_HEIGHT > vh - 8) {
      top = Math.max(8, rect.top - MENU_ESTIMATED_HEIGHT - 6);
    }
    setMenuPos({ top, left });
  }, []);

  const computeSubmenuPosition = useCallback(() => {
    const trigger = moveRowRef.current;
    const menuEl = menuRef.current;
    if (!trigger || !menuEl || typeof window === "undefined") return;
    const tRect = trigger.getBoundingClientRect();
    const mRect = menuEl.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = mRect.right + 6;
    if (left + SUBMENU_WIDTH > vw - 8) {
      left = Math.max(8, mRect.left - SUBMENU_WIDTH - 6);
    }
    const estH = Math.min(240, Math.max(84, (projects.length + 2) * 36));
    let top = tRect.top - 6;
    if (top + estH > vh - 8) {
      top = Math.max(8, vh - estH - 8);
    }
    setSubmenuPos({ top, left });
  }, [projects.length]);

  useLayoutEffect(() => {
    if (!menuOpen) return;
    computeMenuPosition();
  }, [menuOpen, computeMenuPosition]);

  useLayoutEffect(() => {
    if (!projectSubmenuOpen) return;
    computeSubmenuPosition();
  }, [projectSubmenuOpen, computeSubmenuPosition]);

  useEffect(() => {
    if (!renaming) return;
    setDraftTitle(conversation.title);
    const id = requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    });
    return () => cancelAnimationFrame(id);
  }, [renaming, conversation.title]);

  const startRename = useCallback(() => {
    closeMenu();
    setDraftTitle(conversation.title);
    setRenaming(true);
  }, [closeMenu, conversation.title]);

  const commitRename = useCallback(async () => {
    const next = draftTitle.trim();
    setRenaming(false);
    if (!next || next === conversation.title) return;
    setBusy(true);
    try {
      await onRename(conversation.conversation_id, next);
    } finally {
      setBusy(false);
    }
  }, [draftTitle, conversation.conversation_id, conversation.title, onRename]);

  const handleArchiveClick = useCallback(async () => {
    closeMenu();
    setBusy(true);
    try {
      await onArchive(conversation.conversation_id);
    } finally {
      setBusy(false);
    }
  }, [closeMenu, conversation.conversation_id, onArchive]);

  const handleDeleteClick = useCallback(async () => {
    closeMenu();
    setBusy(true);
    try {
      await onDelete(conversation.conversation_id);
    } finally {
      setBusy(false);
    }
  }, [closeMenu, conversation.conversation_id, onDelete]);

  const handleMoveClick = useCallback(
    async (projectId: string | null) => {
      closeMenu();
      if (projectId === (conversation.project_id ?? null)) return;
      setBusy(true);
      try {
        await onMoveToProject(conversation.conversation_id, projectId);
      } finally {
        setBusy(false);
      }
    },
    [closeMenu, conversation.conversation_id, conversation.project_id, onMoveToProject],
  );

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (
        menuRef.current?.contains(target) ||
        submenuRef.current?.contains(target) ||
        moreBtnRef.current?.contains(target)
      ) {
        return;
      }
      closeMenu();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeMenu();
        return;
      }
      const lower = e.key.toLowerCase();
      if (lower === "p") {
        e.preventDefault();
        closeMenu();
        onTogglePin(conversation.conversation_id);
      } else if (lower === "r") {
        e.preventDefault();
        startRename();
      } else if (lower === "a") {
        e.preventDefault();
        void handleArchiveClick();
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
  }, [
    menuOpen,
    closeMenu,
    computeMenuPosition,
    conversation.conversation_id,
    onTogglePin,
    startRename,
    handleArchiveClick,
  ]);

  useEffect(() => () => clearSubmenuTimer(), [clearSubmenuTimer]);

  const showActions = menuOpen;

  return (
    <div
      data-testid={`sidebar-conv-row-${conversation.conversation_id}`}
      data-conversation-failed={hasFailed ? "true" : undefined}
      data-conversation-pinned={isPinned ? "true" : undefined}
      className={`group/chat-row relative flex w-full items-center gap-1 rounded-lg px-2 py-1.5 text-sm transition-colors ${
        isActive || menuOpen
          ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
          : "text-neutral-600 hover:bg-neutral-200/45 dark:text-muted-foreground dark:hover:bg-neutral-800/65"
      } ${busy ? "opacity-60" : ""}`}
    >
      {renaming ? (
        <input
          ref={inputRef}
          type="text"
          aria-label="重命名对话"
          value={draftTitle}
          onChange={(e) => setDraftTitle(e.target.value)}
          onBlur={() => void commitRename()}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void commitRename();
            } else if (e.key === "Escape") {
              e.preventDefault();
              setRenaming(false);
              setDraftTitle(conversation.title);
            }
          }}
          className="min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 py-0.5 text-sm font-normal text-foreground outline-none focus:border-foreground/40"
        />
      ) : (
        <button
          type="button"
          onClick={(e) => {
            if (e.altKey && onOpenInSplit) {
              e.preventDefault();
              onOpenInSplit();
              return;
            }
            onSelect();
          }}
          title={onOpenInSplit ? `${conversation.title}（Alt+点击分屏打开）` : conversation.title}
          className="min-w-0 flex-1 cursor-pointer truncate px-1 py-0.5 text-left"
        >
          {conversation.title}
        </button>
      )}

      {hasFailed && !renaming && (
        <CircleAlert
          aria-label="消息发送失败"
          className="size-3.5 shrink-0 text-destructive/75"
          strokeWidth={1.75}
        />
      )}

      {!renaming && (
        <div
          className="flex shrink-0 items-center justify-end gap-0.5"
          data-testid={`sidebar-conv-actions-${conversation.conversation_id}`}
        >
          {onOpenInSplit && (
            <button
              type="button"
              data-testid={`sidebar-conv-split-${conversation.conversation_id}`}
              aria-label="在分屏中打开"
              title="在分屏中打开"
              onClick={(e) => {
                e.stopPropagation();
                onOpenInSplit();
              }}
              className={`inline-flex h-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-all hover:bg-neutral-300/60 hover:text-foreground dark:hover:bg-neutral-700/70 ${
                showActions
                  ? "w-6 opacity-100"
                  : "w-0 overflow-hidden opacity-0 group-hover/chat-row:w-6 group-hover/chat-row:opacity-100 group-focus-within/chat-row:w-6 group-focus-within/chat-row:opacity-100"
              }`}
            >
              <Columns2 className="size-3.5" />
            </button>
          )}
          <button
            type="button"
            aria-label={isPinned ? "取消置顶" : "置顶对话"}
            title={isPinned ? "取消置顶 (P)" : "置顶 (P)"}
            onClick={(e) => {
              e.stopPropagation();
              onTogglePin(conversation.conversation_id);
            }}
            className={`inline-flex h-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-all hover:bg-neutral-300/60 hover:text-foreground dark:hover:bg-neutral-700/70 ${
              isPinned
                ? "w-6 opacity-80 text-foreground/80"
                : showActions
                  ? "w-6 opacity-100"
                  : "w-0 overflow-hidden opacity-0 group-hover/chat-row:w-6 group-hover/chat-row:opacity-100 group-focus-within/chat-row:w-6 group-focus-within/chat-row:opacity-100 [@media(hover:none)]:w-6 [@media(hover:none)]:opacity-80"
            }`}
          >
            <Pin className={`size-3.5 ${isPinned ? "fill-current" : ""}`} />
          </button>

          <button
            ref={moreBtnRef}
            type="button"
            aria-label="更多对话操作"
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            title="更多操作"
            onClick={(e) => {
              e.stopPropagation();
              if (menuOpen) {
                closeMenu();
              } else {
                computeMenuPosition();
                setMenuOpen(true);
              }
            }}
            className={`inline-flex h-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-all hover:bg-neutral-300/60 hover:text-foreground dark:hover:bg-neutral-700/70 ${
              showActions
                ? "w-6 opacity-100 text-foreground"
                : "w-0 overflow-hidden opacity-0 group-hover/chat-row:w-6 group-hover/chat-row:opacity-100 group-focus-within/chat-row:w-6 group-focus-within/chat-row:opacity-100 [@media(hover:none)]:w-6 [@media(hover:none)]:opacity-80"
            }`}
          >
            <MoreHorizontal className="size-3.5" />
          </button>
        </div>
      )}

      {menuOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <>
            <div
              ref={menuRef}
              role="menu"
              aria-label="对话操作菜单"
              data-testid="sidebar-conv-menu"
              style={{ top: menuPos.top, left: menuPos.left, width: MENU_WIDTH }}
              className="fixed z-[120] rounded-2xl border border-border/80 bg-popover p-1.5 text-popover-foreground shadow-xl"
            >
              {onOpenInSplit && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    closeMenu();
                    onOpenInSplit();
                  }}
                  onMouseEnter={() => {
                    clearSubmenuTimer();
                    setProjectSubmenuOpen(false);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
                >
                  <Columns2 className="size-4 shrink-0" />
                  <span className="flex-1">分屏打开</span>
                </button>
              )}

              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  closeMenu();
                  onTogglePin(conversation.conversation_id);
                }}
                onMouseEnter={() => {
                  clearSubmenuTimer();
                  setProjectSubmenuOpen(false);
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
              >
                {isPinned ? <PinOff className="size-4 shrink-0" /> : <Pin className="size-4 shrink-0" />}
                <span className="flex-1">{isPinned ? "取消置顶" : "置顶"}</span>
                <span className="text-xs text-muted-foreground">P</span>
              </button>

              <button
                type="button"
                role="menuitem"
                onClick={startRename}
                onMouseEnter={() => {
                  clearSubmenuTimer();
                  setProjectSubmenuOpen(false);
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
              >
                <Pencil className="size-4 shrink-0" />
                <span className="flex-1">重命名</span>
                <span className="text-xs text-muted-foreground">R</span>
              </button>

              {onViewDocuments && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    closeMenu();
                    onViewDocuments(conversation.conversation_id);
                  }}
                  onMouseEnter={() => {
                    clearSubmenuTimer();
                    setProjectSubmenuOpen(false);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
                >
                  <FileText className="size-4 shrink-0" />
                  <span className="flex-1">看这个会话的文档</span>
                </button>
              )}

              <button
                ref={moveRowRef}
                type="button"
                role="menuitem"
                aria-haspopup="menu"
                aria-expanded={projectSubmenuOpen}
                onClick={() => setProjectSubmenuOpen((prev) => !prev)}
                onMouseEnter={() => {
                  clearSubmenuTimer();
                  setProjectSubmenuOpen(true);
                }}
                onMouseLeave={() => {
                  clearSubmenuTimer();
                  closeSubmenuTimerRef.current = setTimeout(() => setProjectSubmenuOpen(false), 180);
                }}
                className={`flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground ${
                  projectSubmenuOpen ? "bg-accent text-accent-foreground" : ""
                }`}
              >
                <Folder className="size-4 shrink-0" />
                <span className="flex-1">移至项目</span>
                <ChevronRight className="size-3.5 text-muted-foreground" />
              </button>

              <button
                type="button"
                role="menuitem"
                onClick={() => void handleArchiveClick()}
                onMouseEnter={() => {
                  clearSubmenuTimer();
                  setProjectSubmenuOpen(false);
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
              >
                <Archive className="size-4 shrink-0" />
                <span className="flex-1">归档</span>
                <span className="text-xs text-muted-foreground">A</span>
              </button>

              <button
                type="button"
                role="menuitem"
                onClick={() => void handleDeleteClick()}
                onMouseEnter={() => {
                  clearSubmenuTimer();
                  setProjectSubmenuOpen(false);
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm text-rose-500 transition-colors hover:bg-rose-500/10 dark:text-rose-400"
              >
                <Trash2 className="size-4 shrink-0" />
                <span className="flex-1">删除</span>
              </button>
            </div>

            {projectSubmenuOpen && (
              <div
                ref={submenuRef}
                role="menu"
                aria-label="选择项目"
                data-testid="sidebar-conv-project-submenu"
                style={{ top: submenuPos.top, left: submenuPos.left, width: SUBMENU_WIDTH }}
                onMouseEnter={clearSubmenuTimer}
                onMouseLeave={() => {
                  clearSubmenuTimer();
                  closeSubmenuTimerRef.current = setTimeout(() => setProjectSubmenuOpen(false), 180);
                }}
                className="fixed z-[121] max-h-60 overflow-y-auto rounded-2xl border border-border/80 bg-popover p-1.5 text-popover-foreground shadow-xl"
              >
                {projects.length === 0 ? (
                  <div className="px-2.5 py-2 text-xs text-muted-foreground">暂无可用项目</div>
                ) : (
                  projects.map((proj) => {
                    const selected = conversation.project_id === proj.project_id;
                    return (
                      <button
                        key={proj.project_id}
                        type="button"
                        role="menuitem"
                        onClick={() => void handleMoveClick(proj.project_id)}
                        className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground"
                      >
                        <Folder className="size-3.5 shrink-0 text-muted-foreground" />
                        <span className="min-w-0 flex-1 truncate">{proj.name}</span>
                        {selected && <Check className="size-3.5 shrink-0 text-foreground" />}
                      </button>
                    );
                  })
                )}

                {conversation.project_id && (
                  <>
                    <div className="my-1 border-t border-border/60" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => void handleMoveClick(null)}
                      className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground"
                    >
                      <FolderMinus className="size-3.5 shrink-0" />
                      <span className="flex-1">移出项目</span>
                    </button>
                  </>
                )}

                {onCreateProject && (
                  <>
                    <div className="my-1 border-t border-border/60" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        closeMenu();
                        onCreateProject();
                      }}
                      className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground"
                    >
                      <Plus className="size-3.5 shrink-0" />
                      <span className="flex-1">新建项目</span>
                    </button>
                  </>
                )}
              </div>
            )}
          </>,
          document.body,
        )}
    </div>
  );
}
