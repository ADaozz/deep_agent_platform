"use client";

import { Bell } from "lucide-react";
import React from "react";

/**
 * RareUI-inspired 48x48 circular floating trigger with 3 independent CSS motion layers
 * (outer shake wrapper, ring pulse border, inner bell swing + badge pop) completely decoupled
 * from pointer drag / fixed screen positioning transforms.
 */
export function FloatingTrigger({
  count,
  isOpen,
  isDragging,
  isAlerting,
  motionKey,
  badgePopKey,
  coords,
  handlers,
}: {
  count: number;
  isOpen: boolean;
  isDragging: boolean;
  isAlerting: boolean;
  motionKey: number;
  badgePopKey: number;
  coords: { x: number; y: number };
  handlers: {
    onClick: () => void;
    onPointerDown: (e: React.PointerEvent<HTMLButtonElement>) => void;
    onPointerMove: (e: React.PointerEvent<HTMLButtonElement>) => void;
    onPointerUp: (e: React.PointerEvent<HTMLButtonElement>) => void;
    onPointerCancel: (e: React.PointerEvent<HTMLButtonElement>) => void;
  };
}) {
  const hasBlocking = count > 0;
  const badgeText = count > 99 ? "99+" : String(count);

  return (
    <div
      data-testid="attention-floating-trigger-anchor"
      style={{
        transform: `translate3d(${coords.x}px, ${coords.y}px, 0)`,
        transition: isDragging ? "none" : "transform 220ms cubic-bezier(0.22, 1, 0.36, 1)",
      }}
      className="fixed top-0 left-0 z-40 size-12 touch-none select-none"
    >
      {/* Layer 1: Outer horizontal shake container (never remounts button) */}
      <div
        className={`relative size-12 ${
          isAlerting && hasBlocking
            ? motionKey % 2 === 0
              ? "dap-attention-shake-a"
              : "dap-attention-shake-b"
            : ""
        }`}
      >
        {/* Layer 2: Single expanding border pulse ring (only on new blocking notification) */}
        {isAlerting && hasBlocking && (
          <span
            key={`ring-${motionKey}`}
            aria-hidden="true"
            className="dap-attention-ring-pulse pointer-events-none absolute inset-0 rounded-full border border-foreground/35 dark:border-foreground/45"
          />
        )}

        <button
          type="button"
          data-testid="attention-floating-trigger"
          aria-label={hasBlocking ? `注意力中心，${count} 项待处理` : "注意力中心"}
          aria-expanded={isOpen}
          aria-haspopup="dialog"
          {...handlers}
          className={`relative flex size-12 cursor-pointer items-center justify-center rounded-full border backdrop-blur-md transition-[background-color,border-color,box-shadow,color] duration-150 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none ${
            isOpen
              ? "border-foreground/25 bg-foreground text-background shadow-md"
              : hasBlocking
                ? "border-border/90 bg-card/95 text-foreground shadow-[0_4px_16px_-4px_rgba(15,23,42,0.16)] hover:border-foreground/25 hover:bg-card dark:shadow-[0_6px_20px_-4px_rgba(0,0,0,0.55)]"
                : "border-border/80 bg-card/90 text-muted-foreground shadow-[0_2px_10px_-3px_rgba(15,23,42,0.12)] hover:border-foreground/20 hover:bg-card hover:text-foreground dark:shadow-[0_4px_14px_-4px_rgba(0,0,0,0.45)]"
          } ${isDragging ? "scale-[1.03] cursor-grabbing shadow-lg" : ""}`}
        >
          {/* Layer 3: Inner bell pivoted near top loop */}
          <span
            className={`inline-flex items-center justify-center ${
              isAlerting && hasBlocking
                ? motionKey % 2 === 0
                  ? "dap-attention-bell-swing-a"
                  : "dap-attention-bell-swing-b"
                : ""
            }`}
          >
            <Bell className="size-[21px] stroke-[1.85]" />
          </span>

          {/* Top-right badge: strictly for unresolved blocking items */}
          {hasBlocking && (
            <span
              data-testid="attention-floating-badge"
              className={`pointer-events-none absolute -top-1 -right-1 flex h-[19px] min-w-[19px] items-center justify-center rounded-full px-1 text-[10.5px] leading-none font-semibold tabular-nums shadow-xs ring-2 ring-background ${
                badgePopKey > 0
                  ? badgePopKey % 2 === 0
                    ? "dap-attention-badge-pop-a"
                    : "dap-attention-badge-pop-b"
                  : ""
              } ${
                isOpen
                  ? "bg-amber-500 text-white"
                  : "bg-foreground text-background dark:bg-amber-500 dark:text-neutral-950"
              }`}
            >
              {badgeText}
            </span>
          )}
        </button>
      </div>
    </div>
  );
}
