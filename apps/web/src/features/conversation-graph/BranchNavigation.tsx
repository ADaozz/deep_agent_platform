"use client";

import { Menu } from "@base-ui/react/menu";
import { Popover } from "@base-ui/react/popover";
import { useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ArchiveRestore,
  Check,
  ChevronDown,
  ChevronRight,
  GitBranch,
  Link2,
  Loader2,
  MoreHorizontal,
  Network,
  Pencil,
} from "lucide-react";
import dynamic from "next/dynamic";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { updateBranch, type AuthSession, type BranchItem } from "@/lib/api";
import { cn } from "@/lib/utils";
import { BranchComparisonDialog } from "./BranchComparisonDialog";
import { BranchNameDialog } from "./BranchNameDialog";
import type { ConversationGraphProps } from "./ConversationGraph";
import { branchDisplayName, buildBranchTree } from "./graphModel";

export { BranchNameDialog };

const ConversationGraph = dynamic<ConversationGraphProps>(() => import("./ConversationGraph"), { ssr: false });

const EMPTY_SET: ReadonlySet<string> = new Set();

export function BranchNavigation({
  session,
  conversation,
  branches,
  current,
  select,
  waiting,
  running = EMPTY_SET,
}: {
  session: AuthSession;
  conversation: string;
  branches: BranchItem[];
  current: string;
  select: (branch: string) => void;
  waiting: ReadonlySet<string>;
  running?: ReadonlySet<string>;
}) {
  const [open, setOpen] = useState(false);
  const [openMenuBranchId, setOpenMenuBranchId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busyBranchId, setBusyBranchId] = useState<string | null>(null);

  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const activeConversationRef = useRef(conversation);
  const modalAbortRef = useRef<AbortController | null>(null);

  const modal = useModalHost();
  const client = useQueryClient();

  // Keep conversation guard & abort any in-flight conversation-bound modals on switch/unmount.
  useEffect(() => {
    activeConversationRef.current = conversation;
    const ctrl = new AbortController();
    modalAbortRef.current = ctrl;
    setOpen(false);
    setOpenMenuBranchId(null);
    setError("");
    return () => {
      ctrl.abort();
    };
  }, [conversation]);

  // Auto-close popover cleanly when active branch switches externally (e.g. fork or deep link).
  useEffect(() => {
    setOpen(false);
    setOpenMenuBranchId(null);
  }, [current]);

  const treeEntries = useMemo(() => buildBranchTree(branches), [branches]);
  const currentBranch = useMemo(
    () => branches.find((b) => b.branch_id === current) ?? branches[0],
    [branches, current],
  );

  // Move focus cleanly to current branch item when popover opens; restore to trigger on close.
  const prevOpenRef = useRef(false);
  useEffect(() => {
    if (open && !prevOpenRef.current) {
      const idx = Math.max(
        0,
        treeEntries.findIndex((entry) => entry.branch.branch_id === current),
      );
      window.requestAnimationFrame(() => {
        itemRefs.current[idx]?.focus();
      });
    } else if (!open && prevOpenRef.current) {
      setOpenMenuBranchId(null);
      window.requestAnimationFrame(() => {
        if (document.activeElement === document.body || !document.activeElement) {
          triggerRef.current?.focus();
        }
      });
    }
    prevOpenRef.current = open;
  }, [open, treeEntries, current]);

  const handleRenameOrArchive = useCallback(
    async (branch: BranchItem, rename: boolean) => {
      setOpenMenuBranchId(null);
      const nextName = rename
        ? await modal.open(BranchNameDialog, { initialName: branch.name, action: "保存" }, { signal: modalAbortRef.current?.signal })
        : null;
      if (rename && !nextName) return;
      if (rename && nextName === branch.name) return;

      setBusyBranchId(branch.branch_id);
      setError("");
      try {
        await updateBranch(
          session,
          branch.branch_id,
          nextName ? { name: nextName } : { archived: !branch.archived },
        );
        await client.invalidateQueries({ queryKey: ["conversation-detail", session.tenantId, session.principalId, conversation] });
      } catch {
        setError(
          !rename && !branch.archived
            ? "未能归档，请检查该分支是否有未结束的任务。"
            : "未能更新分支，请稍后重试。",
        );
      } finally {
        setBusyBranchId(null);
      }
    },
    [modal, session, client, conversation],
  );

  const handleOpenGraph = useCallback(async () => {
    setOpen(false);
    setOpenMenuBranchId(null);
    const targetConv = conversation;
    const chosenBranch = await modal.open<Omit<ConversationGraphProps, "resolve" | "dismiss">, string>(
      ConversationGraph,
      { session, branches, current, conversation, waiting, running },
      { canvas: true, signal: modalAbortRef.current?.signal },
    );
    if (chosenBranch && activeConversationRef.current === targetConv && chosenBranch !== current) {
      select(chosenBranch);
    }
  }, [modal, session, branches, current, conversation, waiting, running, select]);

  const handleOpenReferenceDialog = useCallback(() => {
    setOpen(false);
    setOpenMenuBranchId(null);
    void modal.open(
      BranchComparisonDialog,
      { session, branches, target: current },
      { signal: modalAbortRef.current?.signal },
    );
  }, [modal, session, branches, current]);

  const handleTreeKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      if (openMenuBranchId) return;
      const count = treeEntries.length;
      if (count === 0) return;

      const currentIdx = itemRefs.current.findIndex((el) => el === document.activeElement);
      if (event.key === "ArrowDown") {
        event.preventDefault();
        const next = currentIdx < 0 ? 0 : (currentIdx + 1) % count;
        itemRefs.current[next]?.focus();
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        const prev = currentIdx <= 0 ? count - 1 : currentIdx - 1;
        itemRefs.current[prev]?.focus();
      } else if (event.key === "Home") {
        event.preventDefault();
        itemRefs.current[0]?.focus();
      } else if (event.key === "End") {
        event.preventDefault();
        itemRefs.current[count - 1]?.focus();
      }
    },
    [openMenuBranchId, treeEntries.length],
  );

  if (branches.length === 0) return null;

  const waitingCount = waiting.size;
  const runningCount = running.size;

  return (
    <div className="flex shrink-0 items-center justify-end px-3 pt-2 sm:px-5">
      <Popover.Root
        open={open}
        onOpenChange={(nextOpen) => {
          if (!nextOpen && openMenuBranchId) {
            setOpenMenuBranchId(null);
            return;
          }
          setOpen(nextOpen);
        }}
      >
        <Popover.Trigger
          ref={triggerRef}
          type="button"
          aria-label="切换分支"
          data-testid="branch-nav-trigger"
          className={cn(
            "inline-flex h-8 max-w-[min(65vw,16rem)] cursor-pointer items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500/50",
            open
              ? "border-violet-500/45 bg-violet-500/[0.09] text-foreground dark:border-violet-400/45 dark:bg-violet-400/[0.12]"
              : "border-border/70 bg-background/75 text-foreground/85 hover:border-foreground/20 hover:bg-muted/70 hover:text-foreground",
          )}
        >
          <GitBranch
            aria-hidden="true"
            className={cn(
              "size-3.5 shrink-0",
              open ? "text-violet-600 dark:text-violet-300" : "text-muted-foreground",
            )}
          />
          <span className="truncate">{branchDisplayName(currentBranch)}</span>

          {branches.length > 1 && (
            <span className="shrink-0 rounded-full bg-foreground/[0.07] px-1.5 py-0.25 text-[10px] tabular-nums text-muted-foreground">
              {branches.length}
            </span>
          )}

          {runningCount > 0 && (
            <span
              title={`${runningCount} 个分支运行中`}
              aria-label={`${runningCount} 个分支运行中`}
              className="inline-flex shrink-0 items-center text-sky-600 dark:text-sky-400"
            >
              <Loader2 className="size-3 animate-spin" />
            </span>
          )}

          {waitingCount > 0 && (
            <span
              title={`${waitingCount} 个分支等待处理`}
              className="inline-flex shrink-0 items-center gap-1 rounded-full bg-amber-500/15 px-1.5 py-0.25 text-[10px] font-medium tabular-nums text-amber-700 dark:bg-amber-400/15 dark:text-amber-300"
            >
              <span aria-hidden="true" className="size-1.5 rounded-full bg-amber-500" />
              {waitingCount} 待处理
            </span>
          )}

          <ChevronDown
            aria-hidden="true"
            className={cn(
              "size-3 shrink-0 text-muted-foreground transition-transform duration-150",
              open && "rotate-180",
            )}
          />
        </Popover.Trigger>

        <Popover.Portal>
          <Popover.Positioner
            side="bottom"
            align="end"
            sideOffset={8}
            collisionPadding={12}
            className="z-40 outline-none"
          >
            <Popover.Popup
              data-testid="branch-nav-popover"
              aria-label="对话分支"
              className="flex max-h-[min(76dvh,460px)] w-[min(320px,calc(100vw-24px))] flex-col overflow-hidden rounded-2xl border border-border/85 bg-popover/98 text-popover-foreground shadow-[0_14px_38px_-10px_rgba(15,23,42,0.22)] backdrop-blur-xl outline-none data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95 duration-150 dark:shadow-[0_18px_44px_-10px_rgba(0,0,0,0.72)] motion-reduce:animate-none"
            >
              {/* Slim Header */}
              <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/60 px-3.5 py-2.5">
                <span className="text-xs font-semibold tracking-tight text-foreground">对话分支</span>
                <span className="text-[11px] tabular-nums text-muted-foreground">
                  {branches.length} 条路径
                </span>
              </div>

              {/* Compact Hierarchical Branch Tree */}
              <div
                role="tree"
                aria-label="分支层级列表"
                onKeyDown={handleTreeKeyDown}
                className="dap-subtle-scroll min-h-0 flex-1 overflow-y-auto p-1.5"
              >
                {treeEntries.map((entry, idx) => {
                  const { branch, depth, isLastSibling, ancestorContinuation } = entry;
                  const isCurrent = branch.branch_id === current;
                  const isWaiting = waiting.has(branch.branch_id);
                  const isRunning = running.has(branch.branch_id);
                  const isBusy = busyBranchId === branch.branch_id;
                  const isMenuOpen = openMenuBranchId === branch.branch_id;
                  const displayName = branchDisplayName(branch);
                  const clampedDepth = Math.min(depth, 5);

                  return (
                    <div
                      key={branch.branch_id}
                      role="treeitem"
                      aria-level={depth + 1}
                      aria-selected={isCurrent}
                      data-testid={`branch-row-${branch.branch_id}`}
                      data-current={isCurrent ? "true" : "false"}
                      className={cn(
                        "group/branch relative flex items-center gap-1 rounded-xl px-1.5 py-1 transition-colors",
                        isCurrent
                          ? "bg-violet-500/[0.09] dark:bg-violet-400/[0.11]"
                          : "hover:bg-foreground/[0.045]",
                      )}
                    >
                      {/* Main branch switch button (sibling of context menu trigger — no nested buttons) */}
                      <button
                        ref={(el) => {
                          itemRefs.current[idx] = el;
                        }}
                        type="button"
                        aria-current={isCurrent ? "page" : undefined}
                        onClick={() => {
                          setOpen(false);
                          if (branch.branch_id !== current) {
                            select(branch.branch_id);
                          }
                        }}
                        className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-lg py-1 pr-1 pl-1 text-left outline-none focus-visible:ring-2 focus-visible:ring-violet-500/50"
                      >
                        {/* Minimal hairline tree connectors */}
                        {clampedDepth > 0 && (
                          <span aria-hidden="true" className="flex shrink-0 items-center self-stretch">
                            {ancestorContinuation.slice(0, clampedDepth - 1).map((keepLine, col) => (
                              <span key={col} className="relative flex h-full w-3.5 justify-center">
                                {keepLine && (
                                  <span className="absolute inset-y-0 w-px bg-border/80" />
                                )}
                              </span>
                            ))}
                            <span className="relative flex h-5 w-3.5 items-center justify-center">
                              <span
                                className={cn(
                                  "absolute left-1.5 w-px bg-border/80",
                                  isLastSibling ? "top-0 h-2.5" : "inset-y-0",
                                )}
                              />
                              <span className="absolute top-2.5 left-1.5 h-px w-2 bg-border/80" />
                            </span>
                          </span>
                        )}

                        <GitBranch
                          aria-hidden="true"
                          className={cn(
                            "size-3.5 shrink-0",
                            isCurrent
                              ? "text-violet-600 dark:text-violet-300"
                              : branch.archived
                                ? "text-muted-foreground/55"
                                : "text-muted-foreground",
                          )}
                        />

                        <span className="flex min-w-0 flex-1 flex-col">
                          <span className="flex min-w-0 items-center gap-1.5">
                            <span
                              title={displayName}
                              className={cn(
                                "truncate text-[13px] leading-snug",
                                isCurrent
                                  ? "font-medium text-foreground"
                                  : branch.archived
                                    ? "text-muted-foreground"
                                    : "text-foreground/90",
                              )}
                            >
                              {displayName}
                            </span>

                            {/* Branch lifecycle pill — kept separate from ephemeral task state */}
                            {branch.archived && (
                              <span className="shrink-0 rounded-md bg-foreground/[0.06] px-1.5 py-0.25 text-[10px] text-muted-foreground">
                                已归档
                              </span>
                            )}
                          </span>

                          {/* Ephemeral runtime status row (only shown when active/waiting) */}
                          {(isWaiting || isRunning) && (
                            <span className="mt-0.5 flex items-center gap-2 text-[10.5px]">
                              {isRunning && (
                                <span className="inline-flex items-center gap-1 text-sky-600 dark:text-sky-400">
                                  <Loader2 className="size-2.5 animate-spin" />
                                  任务运行中
                                </span>
                              )}
                              {isWaiting && (
                                <span className="inline-flex items-center gap-1 font-medium text-amber-600 dark:text-amber-400">
                                  <span aria-hidden="true" className="size-1.5 rounded-full bg-amber-500" />
                                  等待处理
                                </span>
                              )}
                            </span>
                          )}
                        </span>

                        {isCurrent && (
                          <Check
                            aria-hidden="true"
                            className="size-3.5 shrink-0 text-violet-600 dark:text-violet-300"
                          />
                        )}
                      </button>

                      {/* Context Menu for non-default branches (always accessible on touch, clean on hover) */}
                      {!branch.is_default && (
                        <Menu.Root
                          open={isMenuOpen}
                          onOpenChange={(next) => setOpenMenuBranchId(next ? branch.branch_id : null)}
                        >
                          <Menu.Trigger
                            type="button"
                            disabled={isBusy}
                            aria-label={`更多操作 ${displayName}`}
                            data-testid={`branch-menu-trigger-${branch.branch_id}`}
                            onClick={(e) => e.stopPropagation()}
                            className={cn(
                              "inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-opacity hover:bg-foreground/[0.08] hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500/50 disabled:opacity-40",
                              isMenuOpen
                                ? "bg-foreground/[0.08] text-foreground opacity-100"
                                : "opacity-80 sm:opacity-0 sm:group-hover/branch:opacity-100",
                            )}
                          >
                            {isBusy ? (
                              <Loader2 className="size-3.5 animate-spin" />
                            ) : (
                              <MoreHorizontal className="size-3.5" />
                            )}
                          </Menu.Trigger>

                          <Menu.Portal>
                            <Menu.Positioner
                              side="right"
                              align="start"
                              sideOffset={6}
                              collisionPadding={12}
                              className="z-50 outline-none"
                            >
                              <Menu.Popup
                                data-testid={`branch-menu-${branch.branch_id}`}
                                className="min-w-[136px] rounded-xl border border-border/85 bg-popover p-1 text-xs text-popover-foreground shadow-lg outline-none data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 duration-120"
                              >
                                <Menu.Item
                                  onClick={() => void handleRenameOrArchive(branch, true)}
                                  className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-foreground/90 outline-none transition-colors data-highlighted:bg-muted data-highlighted:text-foreground"
                                >
                                  <Pencil className="size-3.5 text-muted-foreground" />
                                  重命名
                                </Menu.Item>
                                <Menu.Item
                                  onClick={() => void handleRenameOrArchive(branch, false)}
                                  className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-foreground/90 outline-none transition-colors data-highlighted:bg-muted data-highlighted:text-foreground"
                                >
                                  {branch.archived ? (
                                    <>
                                      <ArchiveRestore className="size-3.5 text-muted-foreground" />
                                      恢复分支
                                    </>
                                  ) : (
                                    <>
                                      <Archive className="size-3.5 text-muted-foreground" />
                                      归档分支
                                    </>
                                  )}
                                </Menu.Item>
                              </Menu.Popup>
                            </Menu.Positioner>
                          </Menu.Portal>
                        </Menu.Root>
                      )}
                    </div>
                  );
                })}
              </div>

              {error && (
                <p
                  role="alert"
                  className="mx-2 mb-1.5 rounded-lg bg-destructive/10 px-2.5 py-1.5 text-[11.5px] text-destructive"
                >
                  {error}
                </p>
              )}

              {/* Lightweight Navigation Footer */}
              <div className="shrink-0 border-t border-border/60 p-1.5">
                <button
                  type="button"
                  data-testid="open-conversation-graph-btn"
                  onClick={() => void handleOpenGraph()}
                  className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs font-medium text-foreground/90 transition-colors hover:bg-foreground/[0.05] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500/50"
                >
                  <span className="flex items-center gap-2">
                    <Network className="size-3.5 text-violet-600 dark:text-violet-300" />
                    对话图谱
                  </span>
                  <ChevronRight className="size-3.5 text-muted-foreground/75" />
                </button>

                {branches.length > 1 && !currentBranch?.archived && (
                  <button
                    type="button"
                    data-testid="open-branch-reference-btn"
                    onClick={handleOpenReferenceDialog}
                    className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs text-muted-foreground transition-colors hover:bg-foreground/[0.05] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-500/50"
                  >
                    <span className="flex items-center gap-2">
                      <Link2 className="size-3.5" />
                      跨分支引用
                    </span>
                    <ChevronRight className="size-3.5 opacity-65" />
                  </button>
                )}
              </div>
            </Popover.Popup>
          </Popover.Positioner>
        </Popover.Portal>
      </Popover.Root>
    </div>
  );
}
