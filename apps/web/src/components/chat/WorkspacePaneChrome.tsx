"use client";

import {
  Bot,
  ChevronDown,
  ChevronUp,
  Columns2,
  Maximize2,
  MessageSquare,
  Plus,
  Users,
  X,
} from "lucide-react";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import type { ConversationItem, GroupItem } from "@/lib/api";
import { formatRelativeActivity } from "@/lib/navigation";
import {
  paneTargetIdentity,
  type WorkspacePane,
  type WorkspacePaneTarget,
} from "./multiPane";

const DEFAULT_SPLIT_PICKER_LIMIT = 5;

function parseExecutionTimeMs(iso?: string | null): number {
  if (!iso) return 0;
  const normalized = /([zZ]|[+-]\d{2}:\d{2})$/.test(iso) ? iso : `${iso}Z`;
  const parsed = Date.parse(normalized);
  if (Number.isFinite(parsed)) return parsed;
  const fallback = Date.parse(iso);
  return Number.isFinite(fallback) ? fallback : 0;
}

interface RecentExecutionItem {
  key: string;
  kind: "chat" | "group";
  title: string;
  isManagedBot?: boolean;
  status?: "running" | "waiting" | "paused" | "failed";
  timestampIso?: string;
  timestampMs: number;
  target: WorkspacePaneTarget;
  testId: string;
}

export function WorkspaceSplitPickerButton({
  conversations,
  groups,
  openTargets,
  visibleCount,
  maxVisible,
  hasPreviewDrawer,
  variant = "floating",
  onSelectTarget,
}: {
  conversations: ConversationItem[];
  groups: GroupItem[];
  openTargets: WorkspacePaneTarget[];
  visibleCount: number;
  maxVisible: 1 | 2 | 3;
  hasPreviewDrawer: boolean;
  variant?: "floating" | "header";
  onSelectTarget: (target: WorkspacePaneTarget) => void;
}) {
  const [open, setOpen] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });

  const atCapacity = visibleCount >= maxVisible;
  const openIds = new Set(openTargets.map(paneTargetIdentity).filter((k): k is string => Boolean(k)));

  const updatePos = useCallback(() => {
    const el = triggerRef.current;
    if (!el || typeof window === "undefined") return;
    const rect = el.getBoundingClientRect();
    const width = 288;
    const left = Math.max(12, Math.min(rect.right - width, window.innerWidth - width - 12));
    const top = Math.min(window.innerHeight - 320, rect.bottom + 6);
    setPos({ top: Math.max(12, top), left });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    updatePos();
  }, [open, updatePos]);

  useEffect(() => {
    if (!open) {
      setShowAll(false);
      return;
    }
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", updatePos);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", updatePos);
    };
  }, [open, updatePos]);

  const capacityTitle = atCapacity
    ? hasPreviewDrawer
      ? `文件预览抽屉打开时最多同时显示 ${maxVisible} 个窗口`
      : maxVisible < 3
        ? `当前窗口宽度下最多显示 ${maxVisible} 个窗口（收起左侧菜单栏可多开）`
        : "全屏最多同时打开 3 个窗口"
    : `分屏多开窗口（当前 ${visibleCount}/${maxVisible}）`;

  const recentItems = useMemo<RecentExecutionItem[]>(() => {
    const groupItems: RecentExecutionItem[] = groups
      .filter((g) => !g.archived)
      .map((grp) => {
        const timestampIso = grp.last_activity_at || grp.updated_at || grp.created_at;
        const status: RecentExecutionItem["status"] =
          (grp.running_agent_count ?? 0) > 0
            ? "running"
            : (grp.waiting_action_count ?? 0) > 0
              ? "waiting"
              : undefined;
        return {
          key: `group:${grp.group_id}`,
          kind: "group",
          title: grp.name,
          status,
          timestampIso,
          timestampMs: parseExecutionTimeMs(timestampIso),
          target: { kind: "group", groupId: grp.group_id },
          testId: `split-picker-group-${grp.group_id}`,
        };
      });

    const chatItems: RecentExecutionItem[] = conversations.map((conv) => {
      const status: RecentExecutionItem["status"] =
        conv.session_status === "running" ||
        conv.session_status === "waiting" ||
        conv.session_status === "paused" ||
        conv.session_status === "failed"
          ? conv.session_status
          : undefined;
      const target: WorkspacePaneTarget = {
        kind: "chat", conversationId: conv.conversation_id, branchId: conv.default_branch_id,
      };
      return {
        key: paneTargetIdentity(target)!,
        kind: "chat",
        title: conv.title || "新对话",
        isManagedBot: conv.manager_kind === "group_agent",
        status,
        timestampIso: conv.updated_at,
        timestampMs: parseExecutionTimeMs(conv.updated_at),
        target,
        testId: `split-picker-conv-${conv.conversation_id}`,
      };
    });

    return [...groupItems, ...chatItems].sort((a, b) => {
      if (b.timestampMs !== a.timestampMs) return b.timestampMs - a.timestampMs;
      return a.title.localeCompare(b.title, "zh-CN");
    });
  }, [conversations, groups]);

  const visibleItems = showAll ? recentItems : recentItems.slice(0, DEFAULT_SPLIT_PICKER_LIMIT);
  const hiddenCount = Math.max(0, recentItems.length - DEFAULT_SPLIT_PICKER_LIMIT);

  const renderStatusDot = (status?: RecentExecutionItem["status"]) => {
    if (status === "running") {
      return <span aria-label="执行中" className="size-1.5 shrink-0 rounded-full bg-emerald-500" />;
    }
    if (status === "waiting" || status === "paused") {
      return <span aria-label="待处理" className="size-1.5 shrink-0 rounded-full bg-amber-500" />;
    }
    if (status === "failed") {
      return <span aria-label="执行失败" className="size-1.5 shrink-0 rounded-full bg-rose-500" />;
    }
    return null;
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        data-testid="workspace-add-pane-btn"
        aria-label="分屏多开窗口"
        aria-haspopup="menu"
        aria-expanded={open}
        title={capacityTitle}
        disabled={atCapacity}
        onClick={() => setOpen((v) => !v)}
        className={
          variant === "floating"
            ? "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full border border-border/80 bg-background/85 px-2.5 text-xs font-medium text-muted-foreground shadow-2xs backdrop-blur-sm transition-colors hover:bg-background hover:text-foreground disabled:cursor-not-allowed disabled:opacity-45"
            : "inline-flex size-6.5 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
        }
      >
        {variant === "floating" ? (
          <>
            <Columns2 className="size-3.5 shrink-0" />
            <span>分屏</span>
          </>
        ) : (
          <Plus className="size-3.5 shrink-0" />
        )}
      </button>

      {open &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label="近期执行的会话与群聊"
            data-testid="workspace-split-picker"
            data-base-ui-portal=""
            style={{ position: "fixed", top: pos.top, left: pos.left, width: 288, zIndex: 140 }}
            className="max-h-[min(70vh,26rem)] overflow-y-auto rounded-2xl border border-border/85 bg-popover p-1.5 text-xs text-popover-foreground shadow-xl"
          >
            <div className="flex items-center justify-between border-b border-border/60 px-2.5 pt-1 pb-2">
              <span className="font-medium text-foreground">近期执行的会话与群聊</span>
              <span className="font-mono text-[10.5px] tabular-nums text-muted-foreground">
                {visibleCount}/{maxVisible}
                {hasPreviewDrawer ? " · 含预览" : ""}
              </span>
            </div>

            {visibleItems.length === 0 ? (
              <div className="px-2.5 py-5 text-center text-[11.5px] text-muted-foreground">
                暂无近期执行的会话或群聊
              </div>
            ) : (
              <div className="mt-1 space-y-0.5" data-testid="split-picker-recent-list">
                {visibleItems.map((item) => {
                  const alreadyOpen = openIds.has(item.key);
                  const relTime = formatRelativeActivity(item.timestampIso);
                  return (
                    <button
                      key={item.key}
                      type="button"
                      role="menuitem"
                      data-testid={item.testId}
                      data-item-kind={item.kind}
                      onClick={() => {
                        setOpen(false);
                        onSelectTarget(item.target);
                      }}
                      className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left text-xs text-foreground/90 transition-colors hover:bg-muted"
                    >
                      {item.kind === "group" ? (
                        <Users className="size-3.5 shrink-0 text-muted-foreground" />
                      ) : item.isManagedBot ? (
                        <Bot className="size-3.5 shrink-0 text-muted-foreground" />
                      ) : (
                        <MessageSquare className="size-3.5 shrink-0 text-muted-foreground" />
                      )}
                      <span className="min-w-0 flex-1 truncate">{item.title}</span>
                      {renderStatusDot(item.status)}
                      {alreadyOpen ? (
                        <span className="shrink-0 rounded bg-muted px-1 py-0.5 text-[10px] text-muted-foreground">
                          已打开
                        </span>
                      ) : relTime ? (
                        <span className="shrink-0 text-[10.5px] tabular-nums text-muted-foreground/75">
                          {relTime}
                        </span>
                      ) : null}
                    </button>
                  );
                })}
              </div>
            )}

            {hiddenCount > 0 && (
              <div className="mt-1 border-t border-border/60 pt-1">
                <button
                  type="button"
                  data-testid="split-picker-toggle-more"
                  onClick={() => setShowAll((v) => !v)}
                  className="flex w-full cursor-pointer items-center justify-center gap-1 rounded-xl px-2.5 py-1.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  {showAll ? (
                    <>
                      <ChevronUp className="size-3.5" />
                      <span>收起（仅显示前 5 条）</span>
                    </>
                  ) : (
                    <>
                      <ChevronDown className="size-3.5" />
                      <span>展开其余 {hiddenCount} 条</span>
                    </>
                  )}
                </button>
              </div>
            )}
          </div>,
          document.body,
        )}
    </>
  );
}

export function WorkspacePaneHeader({
  pane,
  paneIndex,
  title,
  isManagedBot = false,
  focused,
  hiddenPanes,
  resolveTitle,
  showAddButton,
  addButtonSlot,
  onFocus,
  onRestoreHiddenPane,
  onSolo,
  onClose,
}: {
  pane: WorkspacePane;
  paneIndex: number;
  title: string;
  isManagedBot?: boolean;
  focused: boolean;
  hiddenPanes: WorkspacePane[];
  resolveTitle: (target: WorkspacePaneTarget) => string;
  showAddButton: boolean;
  addButtonSlot?: React.ReactNode;
  onFocus: () => void;
  onRestoreHiddenPane: (paneId: string) => void;
  onSolo: () => void;
  onClose: () => void;
}) {
  const [hiddenMenuOpen, setHiddenMenuOpen] = useState(false);
  const hiddenBtnRef = useRef<HTMLButtonElement>(null);
  const hiddenMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!hiddenMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (hiddenBtnRef.current?.contains(target) || hiddenMenuRef.current?.contains(target)) return;
      setHiddenMenuOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [hiddenMenuOpen]);

  return (
    <div
      data-testid={`workspace-pane-header-${paneIndex}`}
      data-pane-id={pane.paneId}
      data-pane-focused={focused ? "true" : "false"}
      onClick={onFocus}
      className={`relative flex h-9 shrink-0 items-center justify-between gap-2 border-b px-2.5 text-xs transition-colors ${
        focused
          ? "border-blue-500/25 bg-blue-500/[0.06] text-foreground dark:border-blue-400/25 dark:bg-blue-500/[0.08]"
          : "border-border/55 bg-background/45 text-muted-foreground"
      }`}
    >
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <span
          aria-hidden="true"
          data-testid={`workspace-pane-focus-dot-${paneIndex}`}
          className={`size-2 shrink-0 rounded-full transition-all ${
            focused
              ? "bg-blue-500 ring-2 ring-blue-500/30 dark:bg-blue-400 dark:ring-blue-400/30"
              : "bg-muted-foreground/25"
          }`}
        />
        {pane.target.kind === "group" ? (
          <Users className={`size-3.5 shrink-0 ${focused ? "text-blue-500 dark:text-blue-400" : "text-muted-foreground"}`} />
        ) : isManagedBot ? (
          <Bot className={`size-3.5 shrink-0 ${focused ? "text-blue-500 dark:text-blue-400" : "text-muted-foreground"}`} />
        ) : (
          <MessageSquare className={`size-3.5 shrink-0 ${focused ? "text-blue-500 dark:text-blue-400" : "text-muted-foreground"}`} />
        )}
        <span className={`truncate ${focused ? "font-semibold text-foreground" : "font-medium"}`} title={title}>
          {title}
        </span>
      </div>

      <div className="flex shrink-0 items-center gap-0.5" onClick={(e) => e.stopPropagation()}>
        {showAddButton && hiddenPanes.length > 0 && (
          <div className="relative">
            <button
              ref={hiddenBtnRef}
              type="button"
              data-testid="workspace-hidden-panes-pill"
              title="当前窗口数量受宽屏或预览抽屉自适应限制，点击切换已折叠窗口"
              onClick={() => setHiddenMenuOpen((v) => !v)}
              className="mr-1 inline-flex h-6 cursor-pointer items-center gap-1 rounded-md border border-border/75 bg-muted/60 px-1.5 text-[10.5px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              +{hiddenPanes.length} 折叠
            </button>
            {hiddenMenuOpen && (
              <div
                ref={hiddenMenuRef}
                role="menu"
                className="absolute right-0 top-full z-40 mt-1 w-48 rounded-xl border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
              >
                <div className="px-2 py-1 text-[10px] text-muted-foreground">
                  已自适应折叠（关闭预览抽屉自动恢复）
                </div>
                {hiddenPanes.map((hp) => (
                  <button
                    key={hp.paneId}
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setHiddenMenuOpen(false);
                      onRestoreHiddenPane(hp.paneId);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-muted"
                  >
                    {hp.target.kind === "group" ? (
                      <Users className="size-3 shrink-0 text-muted-foreground" />
                    ) : (
                      <MessageSquare className="size-3 shrink-0 text-muted-foreground" />
                    )}
                    <span className="min-w-0 flex-1 truncate">{resolveTitle(hp.target)}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        {showAddButton && addButtonSlot}
        <button
          type="button"
          data-testid={`workspace-pane-solo-${paneIndex}`}
          aria-label="仅看此窗口"
          title="最大化此窗口"
          onClick={onSolo}
          className="inline-flex size-6.5 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <Maximize2 className="size-3" />
        </button>
        <button
          type="button"
          data-testid={`workspace-pane-close-${paneIndex}`}
          aria-label="关闭窗口"
          title="关闭此窗口"
          onClick={onClose}
          className="inline-flex size-6.5 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X className="size-3.5" />
        </button>
      </div>
    </div>
  );
}
