"use client";

import { cn } from "cn";
import React from "react";

/**
 * Shared top scroll-edge fade mask for collection views (/library, /groups, /workflows).
 * Inner content starts at 42px (below the 40px fade band) so the first row is fully
 * opaque at rest and smoothly fades upward as items scroll beneath the fixed header.
 */
export const COLLECTION_TOP_SCROLL_FADE_MASK =
  "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.12) 12px, rgba(0, 0, 0, 0.65) 26px, #000 40px)";

export interface CollectionScrollAreaProps {
  scrollRef?: React.RefObject<HTMLDivElement | null>;
  onScroll?: React.UIEventHandler<HTMLDivElement>;
  maskTestId?: string;
  scrollTestId?: string;
  ariaLabel?: string;
  className?: string;
  viewportClassName?: string;
  contentClassName?: string;
  children: React.ReactNode;
}

export function CollectionScrollArea({
  scrollRef,
  onScroll,
  maskTestId,
  scrollTestId,
  ariaLabel,
  className,
  viewportClassName,
  contentClassName,
  children,
}: CollectionScrollAreaProps) {
  return (
    <div
      data-testid={maskTestId}
      className={cn("min-h-0 flex-1 overflow-hidden", className)}
      style={{
        WebkitMaskImage: COLLECTION_TOP_SCROLL_FADE_MASK,
        maskImage: COLLECTION_TOP_SCROLL_FADE_MASK,
      }}
    >
      <div
        ref={scrollRef}
        data-testid={scrollTestId}
        aria-label={ariaLabel}
        onScroll={onScroll}
        className={cn(
          "dap-subtle-scroll size-full overflow-x-hidden overflow-y-auto overscroll-contain pt-[42px] pb-4 has-data-[slot=collection-empty]:pb-[42px]",
          viewportClassName,
        )}
      >
        <div className={cn("mx-auto flex min-h-full w-full max-w-[900px] flex-col", contentClassName)}>
          {children}
        </div>
      </div>
    </div>
  );
}
