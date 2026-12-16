"use client";

import { X } from "lucide-react";
import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import type { ActivityOverview, AttentionItem, StandaloneActivityItem } from "@/lib/api";
import { ActivityTab } from "./ActivityTab";
import type { AttentionCenterTab } from "./attentionStore";
import { AttentionTab } from "./AttentionTree";
import { useFloatingPosition } from "./useFloatingPosition";

export function FloatingPanel({
  isOpen,
  activeTab,
  onTabChange,
  onClose,
  triggerCoords,
  viewport,
  triggerSelector = '[data-testid="attention-floating-trigger"]',
  items,
  collapsedNodeIds,
  onToggleCollapse,
  onSelectAttention,
  onDismissAttention,
  activityOverview,
  activityLoading,
  activityError,
  onOpenGroup,
  onSelectStandalone,
}: {
  isOpen: boolean;
  activeTab: AttentionCenterTab;
  onTabChange: (tab: AttentionCenterTab) => void;
  onClose: () => void;
  triggerCoords: { x: number; y: number };
  viewport: { w: number; h: number };
  triggerSelector?: string;
  items: readonly AttentionItem[];
  collapsedNodeIds: Record<string, boolean>;
  onToggleCollapse: (nodeId: string) => void;
  onSelectAttention: (item: AttentionItem) => void;
  onDismissAttention: (itemId: string) => void;
  activityOverview: ActivityOverview | undefined;
  activityLoading: boolean;
  activityError: boolean;
  onOpenGroup: (groupId: string) => void;
  onSelectStandalone: (item: StandaloneActivityItem) => void;
}) {
  const [mounted, setMounted] = useState(false);
  const panelRef = React.useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setMounted(true);
  }, []);

  const pos = useFloatingPosition({
    isOpen,
    triggerX: triggerCoords.x,
    triggerY: triggerCoords.y,
    viewportWidth: viewport.w,
    viewportHeight: viewport.h,
    panelRef,
  });

  useEffect(() => {
    if (!isOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (panelRef.current?.contains(target)) return;
      if (target.closest(triggerSelector)) return;
      // Ignore clicks inside higher-priority shadcn / base-ui modal overlays (z-50)
      if (target.closest('[data-slot="dialog-content"], [data-slot="alert-dialog-content"], [role="dialog"]')) {
        return;
      }
      onClose();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [isOpen, onClose, triggerSelector]);

  if (!mounted || !isOpen || typeof document === "undefined") return null;

  const isBottomSheet = pos.mode === "bottom-sheet";

  const content = (
    <div
      ref={panelRef}
      role="dialog"
      aria-label="注意力中心"
      data-testid="attention-floating-panel"
      data-layout-mode={pos.mode}
      style={
        isBottomSheet
          ? { maxHeight: `${pos.maxHeight}px`, transformOrigin: pos.transformOrigin }
          : {
              top: `${pos.top}px`,
              left: `${pos.left}px`,
              width: `${pos.width}px`,
              maxHeight: `${pos.maxHeight}px`,
              transformOrigin: pos.transformOrigin,
            }
      }
      className={
        isBottomSheet
          ? "fixed inset-x-0 bottom-0 z-40 flex flex-col overflow-hidden rounded-t-2xl border-t border-border bg-card/98 text-card-foreground shadow-2xl backdrop-blur-xl animate-in fade-in-0 slide-in-from-bottom-4 duration-200 motion-reduce:animate-none"
          : "fixed z-40 flex flex-col overflow-hidden rounded-2xl border border-border/90 bg-card/96 text-card-foreground shadow-[0_12px_36px_-8px_rgba(15,23,42,0.20)] backdrop-blur-xl animate-in fade-in-0 zoom-in-95 duration-200 dark:shadow-[0_14px_40px_-8px_rgba(0,0,0,0.65)] motion-reduce:animate-none"
      }
    >
      {/* Sticky Header + 2-Tab Switcher */}
      <div className="shrink-0 border-b border-border/65 px-3.5 pt-3 pb-2.5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-[13.5px] font-semibold tracking-tight text-foreground">注意力中心</h2>
          <button
            type="button"
            aria-label="收起注意力中心"
            onClick={onClose}
            className="cursor-pointer rounded-lg p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <X className="size-3.5" />
          </button>
        </div>

        <div
          role="tablist"
          aria-label="注意力中心视图"
          className="mt-2.5 grid grid-cols-2 gap-1 rounded-xl bg-muted/80 p-1 text-xs font-medium"
        >
          <button
            type="button"
            role="tab"
            data-testid="attention-tab-pending"
            aria-selected={activeTab === "attention"}
            onClick={() => onTabChange("attention")}
            className={`inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-lg py-1.5 transition-colors ${
              activeTab === "attention"
                ? "bg-background text-foreground shadow-2xs"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <span>待处理</span>
            {items.length > 0 && (
              <span className="rounded-full bg-foreground/10 px-1.5 py-0.25 text-[10px] font-semibold tabular-nums text-foreground">
                {items.length}
              </span>
            )}
          </button>

          <button
            type="button"
            role="tab"
            data-testid="attention-tab-activity"
            aria-selected={activeTab === "activity"}
            onClick={() => onTabChange("activity")}
            className={`inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-lg py-1.5 transition-colors ${
              activeTab === "activity"
                ? "bg-background text-foreground shadow-2xs"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <span>动态概览</span>
          </button>
        </div>
      </div>

      {/* Scrollable Content Region with Minimal Overlay Scrollbar */}
      <div className="dap-subtle-scroll min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-3 py-2.5">
        {activeTab === "attention" ? (
          <AttentionTab
            items={items}
            collapsedNodeIds={collapsedNodeIds}
            onToggleCollapse={onToggleCollapse}
            onSelect={onSelectAttention}
            onDismiss={onDismissAttention}
          />
        ) : (
          <ActivityTab
            overview={activityOverview}
            isLoading={activityLoading}
            isError={activityError}
            onOpenGroup={onOpenGroup}
            onSelectStandalone={onSelectStandalone}
          />
        )}
      </div>
    </div>
  );

  return createPortal(content, document.body);
}
