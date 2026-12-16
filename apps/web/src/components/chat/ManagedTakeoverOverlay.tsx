"use client";

import { Loader2 } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import React from "react";

import { cn } from "@/lib/utils";

export interface ManagedTakeoverOverlayProps {
  active: boolean;
  agentName?: string | null;
  busy?: boolean;
  canTerminate?: boolean;
  onTakeover: () => void;
  onTerminate?: () => void;
}

/**
 * Codex-inspired half-locked takeover overlay for role-managed chat sessions.
 *
 * Keeps the underlying conversation viewport completely scrollable by keeping
 * `pointer-events-none` across both the translucent veil and centered status
 * stack, enabling pointer interaction strictly on the action pill buttons.
 */
export function ManagedTakeoverOverlay({
  active,
  agentName,
  busy = false,
  canTerminate = false,
  onTakeover,
  onTerminate,
}: ManagedTakeoverOverlayProps) {
  const reduced = Boolean(useReducedMotion());
  const displayName = agentName?.trim() || "协作角色";
  const transition = reduced ? { duration: 0 } : { duration: 0.2, ease: "easeOut" as const };

  return (
    <AnimatePresence>
      {active && (
        <motion.div
          key="managed-takeover-layer"
          data-testid="managed-takeover-overlay"
          data-reduced-motion={reduced ? "true" : "false"}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={transition}
          className="pointer-events-none absolute inset-0 z-20"
        >
          {/* Translucent frosted veil over the message stream — seamless edge fade, never blocks wheel/touch scrolling */}
          <div
            aria-hidden="true"
            data-testid="managed-takeover-veil"
            className="pointer-events-none absolute inset-0 bg-[#ebebeb]/34 backdrop-blur-[2.5px] dark:bg-[#19191b]/32"
            style={{
              WebkitMaskImage:
                "linear-gradient(to bottom, transparent 0%, #000 5%, #000 95%, transparent 100%)",
              maskImage:
                "linear-gradient(to bottom, transparent 0%, #000 5%, #000 95%, transparent 100%)",
            }}
          />

          {/* Lightweight centered takeover status prompt (airy & borderless-feeling, not a heavy modal dialog) */}
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center px-4 py-6">
            <motion.div
              role="status"
              aria-live="polite"
              data-testid="managed-takeover-card"
              initial={reduced ? { opacity: 1 } : { opacity: 0, y: 4, scale: 0.985 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={reduced ? { opacity: 0 } : { opacity: 0, y: 2, scale: 0.985 }}
              transition={transition}
              className="pointer-events-none flex w-full max-w-[360px] flex-col items-center rounded-3xl bg-[#ebebeb]/76 px-6 py-5 text-center ring-1 ring-black/[0.04] backdrop-blur-md dark:bg-[#1e1e20]/76 dark:ring-white/[0.06]"
            >
              <span
                aria-hidden="true"
                className="mb-3 flex size-8 items-center justify-center rounded-full bg-foreground/[0.06] text-foreground/75"
              >
                <Loader2 className="size-4 animate-spin motion-reduce:animate-none" />
              </span>

              <h2 className="text-[15px] font-semibold tracking-tight text-foreground">
                托管中
              </h2>

              <p className="mt-1.5 text-[13px] leading-relaxed text-muted-foreground">
                {displayName}正在持续处理当前任务，完成后将自动恢复对话
              </p>

              <p className="mt-1 text-xs text-muted-foreground/75">
                你也可以立即接手会话
              </p>

              <div className="pointer-events-auto mt-4 flex flex-wrap items-center justify-center gap-2">
                <button
                  type="button"
                  data-testid="managed-takeover-cta-btn"
                  disabled={busy}
                  onClick={onTakeover}
                  className={cn(
                    "inline-flex h-9 cursor-pointer items-center justify-center rounded-full px-5 text-[13px] font-medium shadow-xs",
                    "bg-neutral-900 text-white hover:bg-neutral-800 active:scale-[0.98]",
                    "dark:bg-neutral-100 dark:text-neutral-900 dark:hover:bg-white",
                    "transition-all duration-150 motion-reduce:transition-none motion-reduce:active:scale-100",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:ring-offset-2 focus-visible:ring-offset-transparent",
                    "disabled:cursor-not-allowed disabled:opacity-55",
                  )}
                >
                  {busy ? "接手中…" : "接手会话"}
                </button>

                {canTerminate && onTerminate && (
                  <button
                    type="button"
                    data-testid="managed-takeover-terminate-btn"
                    disabled={busy}
                    onClick={onTerminate}
                    className={cn(
                      "inline-flex h-9 cursor-pointer items-center justify-center rounded-full px-3.5 text-xs font-medium",
                      "text-rose-600/85 hover:bg-rose-500/10 hover:text-rose-600",
                      "dark:text-rose-400/85 dark:hover:bg-rose-500/15 dark:hover:text-rose-300",
                      "transition-colors duration-150 motion-reduce:transition-none",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/40",
                      "disabled:cursor-not-allowed disabled:opacity-50",
                    )}
                  >
                    终止执行
                  </button>
                )}
              </div>
            </motion.div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

/**
 * Matching subtle frosted veil over the disabled composer during active takeover.
 */
export function ManagedComposerVeil({ active }: { active: boolean }) {
  const reduced = Boolean(useReducedMotion());
  const transition = reduced ? { duration: 0 } : { duration: 0.2, ease: "easeOut" as const };

  return (
    <AnimatePresence>
      {active && (
        <motion.div
          key="managed-composer-veil"
          aria-hidden="true"
          data-testid="managed-takeover-composer-veil"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={transition}
          className="pointer-events-auto absolute inset-0 z-10 cursor-not-allowed rounded-[28px] bg-[#ebebeb]/36 backdrop-blur-[2px] dark:bg-neutral-950/36"
        />
      )}
    </AnimatePresence>
  );
}
