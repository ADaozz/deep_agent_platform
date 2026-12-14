"use client";

import { ArrowDown } from "lucide-react";
import React from "react";

export function ScrollToBottomButton({
  visible,
  onClick,
  hasUnread = false,
  className = "",
}: {
  visible: boolean;
  onClick: () => void;
  hasUnread?: boolean;
  className?: string;
}) {
  return (
    <button
      type="button"
      aria-label="滚动到底部"
      aria-hidden={!visible}
      tabIndex={visible ? 0 : -1}
      data-testid="scroll-to-bottom-btn"
      onClick={onClick}
      className={`group/scroll-to-bottom absolute end-1/2 bottom-[calc(100%+12px)] z-30 flex h-8 w-8 translate-x-1/2 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-[width,opacity,transform] duration-150 ease-out aria-hidden:pointer-events-none aria-hidden:opacity-0 motion-reduce:transition-none print:hidden ${className}`}
    >
      <span className="pointer-events-none relative flex h-full w-8 shrink-0 items-center justify-center rounded-full border border-border/80 bg-background/95 bg-clip-padding text-foreground shadow-md transition-colors group-hover/scroll-to-bottom:bg-muted">
        <ArrowDown className="size-4" strokeWidth={1.75} aria-hidden="true" />
        {hasUnread && (
          <span
            aria-hidden="true"
            className="absolute -top-0.5 -right-0.5 size-2 rounded-full bg-sky-500 ring-2 ring-background"
          />
        )}
      </span>
    </button>
  );
}
