"use client";

import { Check, ChevronDown } from "lucide-react";
import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { cn } from "@/lib/utils";

export interface SelectMenuOption {
  value: string;
  label: string;
  icon?: React.ReactNode;
  description?: string;
}

export function SelectMenu({
  options,
  value,
  onChange,
  disabled = false,
  ariaLabel,
  testId,
  placeholder = "请选择",
  variant = "default",
  className,
}: {
  options: SelectMenuOption[];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  ariaLabel: string;
  testId?: string;
  placeholder?: string;
  variant?: "default" | "pill";
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<{ top: number; left: number; minWidth: number; above: boolean } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listId = useId();

  const selected = options.find((o) => o.value === value);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const updatePosition = () => {
      const el = triggerRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const menuWidth = Math.max(rect.width, 180);
      const estimatedHeight = Math.min(280, options.length * 40 + 16);
      const spaceBelow = window.innerHeight - rect.bottom;
      const above = spaceBelow < estimatedHeight && rect.top > estimatedHeight;
      const left = Math.max(12, Math.min(rect.left, window.innerWidth - menuWidth - 12));
      const top = above ? Math.max(12, rect.top - 6) : Math.min(window.innerHeight - 12, rect.bottom + 6);
      setCoords({ top, left, minWidth: menuWidth, above });
    };
    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [open, options.length]);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (triggerRef.current?.contains(target) || listRef.current?.contains(target)) return;
      setOpen(false);
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  const handleSelect = (nextValue: string) => {
    setOpen(false);
    if (nextValue !== value) {
      onChange(nextValue);
    }
    triggerRef.current?.focus();
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        data-testid={testId}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        disabled={disabled}
        onClick={() => !disabled && setOpen((v) => !v)}
        className={cn(
          variant === "pill"
            ? "inline-flex h-9 max-w-full cursor-pointer items-center justify-between gap-2 rounded-full border border-border/80 bg-background/80 px-3 text-xs font-medium text-foreground transition-colors hover:bg-muted/70 focus-visible:border-foreground/30 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50"
            : "inline-flex h-8 max-w-full cursor-pointer items-center justify-between gap-2 rounded-xl border border-black/[0.08] bg-background px-2.5 text-xs font-medium text-foreground shadow-2xs transition-colors hover:bg-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-white/[0.1] dark:bg-neutral-900/90 dark:hover:bg-neutral-800/90",
          className,
        )}
      >
        <span className="flex min-w-0 items-center gap-1.5">
          {selected?.icon && <span className="shrink-0 text-muted-foreground">{selected.icon}</span>}
          <span className={cn("truncate", !selected && "text-muted-foreground")}>
            {selected?.label ?? placeholder}
          </span>
        </span>
        <ChevronDown
          className={cn(
            "size-3.5 shrink-0 text-muted-foreground transition-transform duration-150",
            open && "rotate-180",
          )}
        />
      </button>

      {open &&
        coords &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={listRef}
            id={listId}
            role="listbox"
            data-base-ui-portal=""
            aria-label={ariaLabel}
            style={{
              position: "fixed",
              left: coords.left,
              top: coords.top,
              minWidth: coords.minWidth,
              transform: coords.above ? "translateY(-100%)" : undefined,
              zIndex: 150,
            }}
            className="max-h-72 max-w-[min(20rem,calc(100vw-1.5rem))] overflow-y-auto rounded-2xl border border-black/[0.08] bg-white p-1.5 shadow-xl dark:border-white/[0.1] dark:bg-neutral-900"
          >
            {options.map((opt) => {
              const isSelected = opt.value === value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => handleSelect(opt.value)}
                  className={cn(
                    "flex w-full cursor-pointer items-center justify-between gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs transition-colors",
                    isSelected
                      ? "bg-muted font-medium text-foreground"
                      : "text-foreground/85 hover:bg-muted/60 hover:text-foreground",
                  )}
                >
                  <span className="flex min-w-0 items-center gap-2">
                    {opt.icon && <span className="shrink-0 text-muted-foreground">{opt.icon}</span>}
                    <span className="min-w-0">
                      <span className="block truncate">{opt.label}</span>
                      {opt.description && (
                        <span className="block truncate text-[11px] font-normal text-muted-foreground">
                          {opt.description}
                        </span>
                      )}
                    </span>
                  </span>
                  {isSelected && <Check className="size-3.5 shrink-0 text-foreground" />}
                </button>
              );
            })}
          </div>,
          document.body,
        )}
    </>
  );
}
