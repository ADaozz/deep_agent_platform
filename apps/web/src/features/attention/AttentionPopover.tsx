"use client";

import { AlertCircle, Bell, ChevronDown, Plug, ShieldAlert, X } from "lucide-react";
import React, { useState } from "react";

import type { AttentionItem } from "@/lib/api";

function kindIcon(kind: AttentionItem["kind"]) {
  if (kind === "approval") return <ShieldAlert className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" />;
  if (kind === "connector_auth") return <Plug className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" />;
  return <AlertCircle className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" />;
}

export function AttentionPopover({
  items,
  onSelect,
  onDismiss,
}: {
  items: AttentionItem[];
  onSelect: (item: AttentionItem) => void;
  onDismiss: (itemId: string) => void;
}) {
  const [open, setOpen] = useState(false);

  // Only surface blocking items requiring user interaction (approvals, human input, expired connector auth).
  // System/message send failures are shown inline on the conversation item & in-chat retry bubble instead.
  const blockingItems = items.filter((item) => item.kind !== "run_failed");

  // Strictly hidden when there are zero blocking L3 items requiring user action.
  if (blockingItems.length === 0) return null;

  return (
    <div className="px-2.5 pt-2" data-testid="attention-section">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs font-medium text-amber-900 transition-colors hover:bg-amber-500/15 dark:text-amber-200"
      >
        <span className="inline-flex items-center gap-2">
          <Bell className="size-3.5 shrink-0" />
          <span>待处理 · {blockingItems.length}</span>
        </span>
        <ChevronDown className={`size-3.5 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>

      {open && (
        <div
          role="region"
          aria-label="待处理事项"
          className="mt-1.5 max-h-60 space-y-1 overflow-y-auto rounded-xl border border-border bg-background p-1.5 shadow-sm"
        >
          {blockingItems.map((item) => (
            <div
              key={item.item_id}
              className="group flex items-start gap-1.5 rounded-lg p-1.5 transition-colors hover:bg-muted"
            >
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onSelect(item);
                }}
                className="flex min-w-0 flex-1 items-start gap-2 text-left"
              >
                <span className="mt-0.5">{kindIcon(item.kind)}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium text-foreground">{item.summary}</span>
                  {item.conversation_title && (
                    <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
                      {item.conversation_title}
                      {item.branch_name && item.branch_name !== "主干" ? ` · ${item.branch_name}` : ""}
                    </span>
                  )}
                </span>
              </button>
              {item.dismissible && (
                <button
                  type="button"
                  aria-label="忽略提示"
                  onClick={() => onDismiss(item.item_id)}
                  className="rounded p-1 text-muted-foreground opacity-60 hover:bg-background hover:text-foreground group-hover:opacity-100"
                >
                  <X className="size-3" />
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
