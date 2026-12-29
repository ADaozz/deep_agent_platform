"use client";

import { AnimatePresence, motion, useReducedMotion, type Transition } from "motion/react";
import React, { useId } from "react";

import { cn } from "@/lib/utils";

const EASE_OUT: [number, number, number, number] = [0.2, 0, 0, 1];
const PANEL_TRANSITION: Transition = { duration: 0.18, ease: EASE_OUT };
const INSTANT_TRANSITION: Transition = { duration: 0 };

export interface AnimatedDisclosureProps {
  open: boolean;
  children: React.ReactNode;
  className?: string;
}

/**
 * Progressive-disclosure height/opacity container (180ms ease-out, zero bounce).
 * Instantly reveals/hides under prefers-reduced-motion so users never wait on motion.
 */
export function AnimatedDisclosure({ open, children, className }: AnimatedDisclosureProps) {
  const reduced = Boolean(useReducedMotion());

  if (reduced) {
    if (!open) return null;
    return <div className={className}>{children}</div>;
  }

  return (
    <AnimatePresence initial={false}>
      {open && (
        <motion.div
          key="disclosure-content"
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: "auto", opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
          transition={PANEL_TRANSITION}
          className={cn("overflow-hidden", className)}
        >
          {children}
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export interface SegmentedTabItem<T extends string> {
  id: T;
  label: React.ReactNode;
  badge?: React.ReactNode;
  testId?: string;
  disabled?: boolean;
}

export interface AnimatedSegmentedTabsProps<T extends string> {
  items: readonly SegmentedTabItem<T>[];
  value: T;
  onValueChange: (next: T) => void;
  ariaLabel?: string;
  testId?: string;
  className?: string;
  tabClassName?: string;
  size?: "sm" | "md";
}

/**
 * Restraint-first segmented tabs with a crisp 180ms ease-out sliding pill indicator
 * (scoped via useId so multiple instances never collide, zero spring overshoot).
 */
export function AnimatedSegmentedTabs<T extends string>({
  items,
  value,
  onValueChange,
  ariaLabel,
  testId,
  className,
  tabClassName,
  size = "sm",
}: AnimatedSegmentedTabsProps<T>) {
  const layoutId = useId();
  const reduced = Boolean(useReducedMotion());
  const transition = reduced ? INSTANT_TRANSITION : PANEL_TRANSITION;

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      data-testid={testId}
      className={cn(
        "grid items-center rounded-lg border border-border/70 bg-muted/55 p-0.5",
        className,
      )}
      style={{ gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))` }}
    >
      {items.map((item) => {
        const active = item.id === value;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            disabled={item.disabled}
            data-testid={item.testId}
            onClick={() => onValueChange(item.id)}
            className={cn(
              "relative z-0 flex cursor-pointer items-center justify-center gap-1.5 rounded-[7px] font-medium transition-colors duration-150 ease-out outline-none focus-visible:ring-2 focus-visible:ring-ring/60 disabled:pointer-events-none disabled:opacity-50",
              size === "md" ? "h-8 px-3 text-xs" : "h-7 px-2 text-[11px]",
              active ? "text-foreground" : "text-muted-foreground hover:text-foreground/85",
              tabClassName,
            )}
          >
            {active && (
              <motion.span
                layoutId={layoutId}
                transition={transition}
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 -z-10 rounded-[6px] bg-background shadow-[0_1px_2px_rgba(0,0,0,0.06)] ring-1 ring-border/70 dark:shadow-[0_1px_2px_rgba(0,0,0,0.35)]"
              />
            )}
            <span className="truncate">{item.label}</span>
            {item.badge}
          </button>
        );
      })}
    </div>
  );
}
