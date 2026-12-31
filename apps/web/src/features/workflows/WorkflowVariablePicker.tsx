"use client";

import { Check, Search } from "lucide-react";
import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import type { WorkflowVariable } from "./workflowGraph";

const TYPE_DISPLAY: Record<string, string> = {
  string: "String",
  number: "Number",
  boolean: "Boolean",
  json: "Object",
  object: "Object",
  array: "Array",
  list: "Array",
  file: "File",
  date_range: "DateRange",
  secret: "Secret",
  llm: "LLM",
};

function varTone(path: string): { badgeClass: string; textClass: string; glyph: string } {
  if (path.startsWith("sys.")) {
    return {
      badgeClass: "border-amber-500/45 bg-amber-500/12 text-amber-500",
      textClass: "text-amber-600 dark:text-amber-400",
      glyph: "x",
    };
  }
  if (path.startsWith("env.")) {
    return {
      badgeClass: "border-emerald-500/45 bg-emerald-500/12 text-emerald-500",
      textClass: "text-emerald-600 dark:text-emerald-400",
      glyph: "E",
    };
  }
  return {
    badgeClass: "border-sky-500/45 bg-sky-500/12 text-sky-500 dark:text-sky-400",
    textClass: "text-sky-700 dark:text-sky-400",
    glyph: "x",
  };
}

export function VariableGlyph({ path }: { path: string }) {
  const tone = varTone(path);
  return (
    <span
      aria-hidden="true"
      className={`inline-flex size-4 shrink-0 items-center justify-center rounded border font-mono text-[9.5px] font-semibold leading-none ${tone.badgeClass}`}
    >
      {tone.glyph}
    </span>
  );
}

/**
 * Dify-style unified variable chip trigger + searchable grouped popover menu.
 * Replaces generic SelectMenu for variable bindings in Condition rules, Code node inputs, etc.
 */
export function VariablePickerTrigger({
  value,
  onChange,
  variables,
  ariaLabel,
  testId,
  placeholder = "设置变量值",
  disabled = false,
  fullWidth = false,
}: {
  value: string;
  onChange: (nextPath: string) => void;
  variables: WorkflowVariable[];
  ariaLabel: string;
  testId?: string;
  placeholder?: string;
  disabled?: boolean;
  fullWidth?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const [coords, setCoords] = useState<{ top: number; left: number; width: number; above: boolean } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const listId = useId();

  const cleanValue = useMemo(() => {
    const trimmed = (value || "").trim();
    const match = /^\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}$/.exec(trimmed);
    return match ? match[1] : trimmed;
  }, [value]);

  const allVariables = useMemo(() => {
    if (!cleanValue || variables.some((v) => v.path === cleanValue)) return variables;
    return [
      ...variables,
      { path: cleanValue, label: cleanValue, group: "当前引用", kind: "string" },
    ];
  }, [variables, cleanValue]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return allVariables;
    return allVariables.filter(
      (v) =>
        v.path.toLowerCase().includes(q) ||
        v.label.toLowerCase().includes(q) ||
        v.group.toLowerCase().includes(q),
    );
  }, [allVariables, query]);

  const grouped = useMemo(() => {
    const order: string[] = [];
    const map = new Map<string, WorkflowVariable[]>();
    for (const item of filtered) {
      if (!map.has(item.group)) {
        map.set(item.group, []);
        order.push(item.group);
      }
      map.get(item.group)!.push(item);
    }
    return order.map((group) => ({ group, items: map.get(group)! }));
  }, [filtered]);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const updatePosition = () => {
      const el = triggerRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const width = Math.max(rect.width, 260);
      const estimatedHeight = 300;
      const spaceBelow = window.innerHeight - rect.bottom;
      const above = spaceBelow < estimatedHeight && rect.top > estimatedHeight;
      const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
      const top = above ? Math.max(12, rect.top - 6) : Math.min(window.innerHeight - 12, rect.bottom + 6);
      setCoords({ top, left, width, above });
    };
    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target) || panelRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const handleSelect = (path: string) => {
    setOpen(false);
    setQuery("");
    if (path !== cleanValue) onChange(path);
    triggerRef.current?.focus();
  };

  const selectedMeta = allVariables.find((v) => v.path === cleanValue);
  const selectedTone = cleanValue ? varTone(cleanValue) : null;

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
        onClick={() => {
          if (disabled) return;
          setActiveIdx(0);
          setQuery("");
          setOpen((v) => !v);
        }}
        className={`inline-flex h-7 max-w-full cursor-pointer items-center gap-1.5 rounded-md border px-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#155EEF]/60 disabled:cursor-not-allowed disabled:opacity-50 ${
          fullWidth ? "w-full" : ""
        } ${
          cleanValue
            ? "border-border/75 bg-muted/60 hover:bg-muted dark:border-white/[0.08] dark:bg-black/45 dark:hover:bg-black/65"
            : "border-border/70 bg-muted/35 text-muted-foreground hover:bg-muted/60 dark:border-white/[0.08] dark:bg-white/[0.05] dark:hover:bg-white/[0.09]"
        }`}
      >
        {cleanValue && selectedTone ? (
          <>
            <VariableGlyph path={cleanValue} />
            <span className={`min-w-0 truncate font-mono text-[11.5px] font-medium ${selectedTone.textClass}`}>
              {cleanValue}
            </span>
          </>
        ) : (
          <>
            <span className="shrink-0 font-mono text-[11px] text-muted-foreground/75">{"{x}"}</span>
            <span className="min-w-0 truncate text-xs text-muted-foreground/80">{placeholder}</span>
          </>
        )}
      </button>

      {open &&
        coords &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={panelRef}
            id={listId}
            role="listbox"
            aria-label={ariaLabel}
            data-testid={testId ? `${testId}-menu` : "variable-picker-menu"}
            data-base-ui-portal=""
            style={{
              position: "fixed",
              left: coords.left,
              top: coords.top,
              width: coords.width,
              transform: coords.above ? "translateY(-100%)" : undefined,
              zIndex: 160,
            }}
            className="overflow-hidden rounded-xl border border-border/90 bg-popover text-popover-foreground shadow-2xl dark:border-white/[0.1] dark:bg-[#1c1d22]"
          >
            {/* Top Search Bar */}
            <div className="border-b border-border/60 p-2 dark:border-white/[0.07]">
              <div className="flex items-center gap-1.5 rounded-lg border border-border/70 bg-muted/40 px-2 py-1 dark:border-white/[0.08] dark:bg-white/[0.04]">
                <Search className="size-3.5 shrink-0 text-muted-foreground/75" />
                <input
                  type="text"
                  autoFocus
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setActiveIdx(0);
                  }}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing) return;
                    if (e.key === "ArrowDown" && filtered.length) {
                      e.preventDefault();
                      setActiveIdx((i) => (i + 1) % filtered.length);
                    } else if (e.key === "ArrowUp" && filtered.length) {
                      e.preventDefault();
                      setActiveIdx((i) => (i - 1 + filtered.length) % filtered.length);
                    } else if (e.key === "Enter" && filtered[activeIdx]) {
                      e.preventDefault();
                      handleSelect(filtered[activeIdx].path);
                    }
                  }}
                  placeholder="搜索变量"
                  aria-label="搜索变量"
                  className="min-w-0 flex-1 bg-transparent text-xs text-foreground outline-none placeholder:text-muted-foreground/60"
                />
              </div>
            </div>

            {/* Grouped Variable Rows */}
            <div className="max-h-64 overflow-y-auto p-1.5">
              {grouped.length === 0 ? (
                <div className="px-2 py-6 text-center text-xs text-muted-foreground">
                  {allVariables.length ? "没有匹配的变量" : "暂无可选变量"}
                </div>
              ) : (
                grouped.map(({ group, items }) => (
                  <div key={group} className="mb-1.5 last:mb-0">
                    <div className="px-2 pt-1 pb-1 text-[10.5px] font-medium text-muted-foreground/80">
                      {group}
                    </div>
                    <div className="space-y-0.5">
                      {items.map((item) => {
                        const flatIdx = filtered.indexOf(item);
                        const isSelected = item.path === cleanValue;
                        const isFocused = flatIdx === activeIdx;
                        const shortName = item.path.startsWith("inputs.")
                          ? item.path.slice("inputs.".length)
                          : item.path.startsWith("sys.") || item.path.startsWith("env.")
                            ? item.path
                            : item.label || item.path;
                        const typeText = TYPE_DISPLAY[item.kind] ?? item.kind;
                        return (
                          <button
                            key={item.path}
                            type="button"
                            role="option"
                            aria-selected={isSelected}
                            title={item.path}
                            onMouseEnter={() => setActiveIdx(flatIdx)}
                            onClick={() => handleSelect(item.path)}
                            className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition-colors ${
                              isSelected || isFocused
                                ? "bg-muted text-foreground dark:bg-white/[0.08]"
                                : "text-foreground/90 hover:bg-muted/60 dark:hover:bg-white/[0.05]"
                            }`}
                          >
                            <span className="flex min-w-0 items-center gap-1.5">
                              <VariableGlyph path={item.path} />
                              <span className="truncate font-mono text-[11.5px] font-medium">
                                {shortName}
                              </span>
                            </span>
                            <span className="flex shrink-0 items-center gap-1.5">
                              <span className="font-mono text-[10.5px] text-muted-foreground/80">
                                {typeText}
                              </span>
                              {isSelected && <Check className="size-3 text-[#155EEF]" />}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ))
              )}
              {selectedMeta && cleanValue && (
                <div className="mt-1 border-t border-border/50 px-2 pt-1.5 pb-0.5 font-mono text-[10px] text-muted-foreground/70 dark:border-white/[0.06]">
                  {`{{${selectedMeta.path}}}`}
                </div>
              )}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
