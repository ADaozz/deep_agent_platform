"use client";

import { Bot, Loader2 } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import React from "react";

import { cn } from "@/lib/utils";

export interface ManagedComposerVeilProps {
  active: boolean;
  mode?: "active" | "idle";
  status?: string;
  agentName?: string | null;
  busy?: boolean;
  canTerminate?: boolean;
  onTakeover?: () => void;
  onTerminate?: () => void;
}

/**
 * Composer-only gray-out lock for Bot-dispatched managed chat sessions.
 *
 * Intentionally locks ONLY the bottom input box while leaving the entire
 * conversation message viewport crisp, full-contrast, scrollable, and
 * text-selectable so users can freely inspect live agent execution traces.
 */
export function ManagedComposerVeil({
  active,
  mode = "active",
  status,
  agentName,
  busy = false,
  canTerminate = false,
  onTakeover,
  onTerminate,
}: ManagedComposerVeilProps) {
  const reduced = Boolean(useReducedMotion());
  const displayName = agentName?.trim() || "Bot";
  const isActive = mode === "active";
  const showHintOnly = !isActive && status && status !== "idle";
  const transition = reduced ? { duration: 0 } : { duration: 0.16, ease: "easeOut" as const };

  return (
    <AnimatePresence>
      {active && (
        <motion.div
          key="managed-composer-veil"
          role="status"
          aria-live="polite"
          data-testid="managed-takeover-composer-veil"
          data-lock-mode={mode}
          data-reduced-motion={reduced ? "true" : "false"}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={transition}
          className={cn(
            "pointer-events-auto absolute inset-0 z-10 flex cursor-not-allowed items-center justify-between gap-2 rounded-[28px] px-3 py-2",
            "bg-neutral-100/[0.97] ring-1 ring-inset ring-black/[0.08]",
            "dark:bg-[#1e1e20]/[0.97] dark:ring-white/[0.1]",
          )}
        >
          <div className="flex min-w-0 items-center gap-2.5">
            <span
              aria-hidden="true"
              className="flex size-7 shrink-0 items-center justify-center rounded-full bg-foreground/[0.07] text-foreground/75"
            >
              {isActive ? (
                <Loader2 className="size-3.5 animate-spin motion-reduce:animate-none" />
              ) : (
                <Bot className="size-3.5" />
              )}
            </span>
            {showHintOnly ? (
              <p className="text-xs text-muted-foreground">接手后可继续对话</p>
            ) : (
              <div className="min-w-0 text-left">
                <p className="truncate text-[13px] font-medium leading-tight text-foreground">
                  {isActive ? `${displayName} 正在执行任务` : `${displayName} 托管待命中`}
                </p>
                <p className="mt-0.5 truncate text-[11px] leading-tight text-muted-foreground">
                  {isActive
                    ? "消息区可正常滚动预览，如需直接发言请先接手会话"
                    : "输入框已锁定，点击右侧「接手会话」即可直接对话"}
                </p>
              </div>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {canTerminate && onTerminate && (
              <button
                type="button"
                data-testid="managed-takeover-terminate-btn"
                disabled={busy}
                onClick={onTerminate}
                className={cn(
                  "inline-flex h-8 cursor-pointer items-center justify-center rounded-full px-3 text-xs font-medium",
                  "text-rose-600/90 hover:bg-rose-500/10 hover:text-rose-600",
                  "dark:text-rose-400/90 dark:hover:bg-rose-500/15 dark:hover:text-rose-300",
                  "transition-colors duration-150 motion-reduce:transition-none",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/40",
                  "disabled:cursor-not-allowed disabled:opacity-50",
                )}
              >
                终止执行
              </button>
            )}

            {onTakeover && (
              <button
                type="button"
                data-testid="managed-takeover-cta-btn"
                disabled={busy}
                onClick={onTakeover}
                className={cn(
                  "inline-flex h-8 cursor-pointer items-center justify-center rounded-full px-3.5 text-xs font-medium",
                  "bg-neutral-900 text-white hover:bg-neutral-800",
                  "dark:bg-neutral-100 dark:text-neutral-900 dark:hover:bg-white",
                  "transition-colors duration-150 motion-reduce:transition-none",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:ring-offset-1",
                  "disabled:cursor-not-allowed disabled:opacity-55",
                )}
              >
                {busy ? "接手中…" : "接手会话"}
              </button>
            )}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
