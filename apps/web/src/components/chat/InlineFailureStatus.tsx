"use client";

import React, { useId, useState } from "react";
import { CircleAlert, Loader2, RefreshCw } from "lucide-react";

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

/**
 * Strip technical stack traces, URLs, or internal diagnostics so default hover/expand details stay human-readable.
 */
export function sanitizeFailureDetail(detail: string | null | undefined): string | null {
  const raw = String(detail ?? "").trim();
  if (!raw) return null;
  if (/traceback\s*\(|file\s+"[^"]+"|exception\s+in\s+|stack:|https?:\/\/127\.0\.0\.1|postgresql:\/\//i.test(raw)) {
    return "服务执行时遇到异常，可重试或稍后再试。";
  }
  const singleLine = raw.replace(/\s+/g, " ").trim();
  return singleLine.length > 160 ? `${singleLine.slice(0, 159)}…` : singleLine;
}

export interface InlineFailureStatusProps {
  label: string;
  actionLabel: string;
  retrying?: boolean;
  detail?: string | null;
  onRetry?: () => void;
  testId?: string;
  className?: string;
}

/**
 * Minimal RareUI / shadcn/ui inline failure status with subtle destructive icon/text,
 * hover Tooltip + click-to-expand detail, and a neutral ghost retry button.
 */
export function InlineFailureStatus({
  label,
  actionLabel,
  retrying = false,
  detail,
  onRetry,
  testId,
  className,
}: InlineFailureStatusProps) {
  const [expanded, setExpanded] = useState(false);
  const detailId = useId();
  const safeDetail = sanitizeFailureDetail(detail);
  const hasDistinctDetail = Boolean(safeDetail && safeDetail !== label);

  const labelContent = (
    <span className="inline-flex items-center gap-1 text-xs leading-5 text-destructive/80">
      <CircleAlert className="size-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );

  return (
    <TooltipProvider delay={250}>
      <div
        role="status"
        data-testid={testId}
        className={cn("inline-flex flex-col gap-0.5", className)}
      >
        <div className="inline-flex flex-wrap items-center gap-1.5">
          {hasDistinctDetail ? (
            <Tooltip>
              <TooltipTrigger
                type="button"
                aria-expanded={expanded}
                aria-controls={expanded ? detailId : undefined}
                onClick={() => setExpanded((prev) => !prev)}
                className="inline-flex cursor-pointer items-center rounded-sm outline-none transition-opacity hover:opacity-90 focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                {labelContent}
              </TooltipTrigger>
              <TooltipContent side="top" className="max-w-xs break-words">
                {safeDetail}
              </TooltipContent>
            </Tooltip>
          ) : (
            labelContent
          )}

          {onRetry && (
            <button
              type="button"
              disabled={retrying}
              aria-busy={retrying}
              data-testid={testId ? `${testId}-retry` : undefined}
              onClick={onRetry}
              className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-md px-1.5 text-xs font-normal text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-60"
            >
              {retrying ? (
                <>
                  <Loader2 className="size-3 shrink-0 animate-spin" strokeWidth={1.75} aria-hidden="true" />
                  <span>重试中</span>
                </>
              ) : (
                <>
                  <RefreshCw className="size-3 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                  <span>{actionLabel}</span>
                </>
              )}
            </button>
          )}
        </div>

        {expanded && hasDistinctDetail && (
          <p
            id={detailId}
            data-testid={testId ? `${testId}-detail` : undefined}
            className="text-xs leading-relaxed text-muted-foreground [overflow-wrap:anywhere]"
          >
            {safeDetail}
          </p>
        )}
      </div>
    </TooltipProvider>
  );
}
