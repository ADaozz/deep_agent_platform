"use client";

import { cn } from "cn";
import { ChevronLeft, ChevronRight } from "lucide-react";
import React from "react";

export interface ListPaginationProps {
  totalItems: number;
  page: number;
  pageSize: number;
  onPageChange: (nextPage: number) => void;
  onPageSizeChange?: (nextSize: number) => void;
  pageSizeOptions?: readonly number[];
  testId?: string;
  className?: string;
}

function buildPageTokens(current: number, total: number): Array<number | "ellipsis"> {
  if (total <= 5) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  const pages = new Set<number>([1, total, current, current - 1, current + 1]);
  const sorted = Array.from(pages)
    .filter((p) => p >= 1 && p <= total)
    .sort((a, b) => a - b);
  const out: Array<number | "ellipsis"> = [];
  for (let i = 0; i < sorted.length; i++) {
    if (i > 0 && sorted[i] - sorted[i - 1] > 1) {
      out.push("ellipsis");
    }
    out.push(sorted[i]);
  }
  return out;
}

export function ListPagination({
  totalItems,
  page,
  pageSize,
  onPageChange,
  onPageSizeChange,
  pageSizeOptions = [10, 20, 50],
  testId = "list-pagination",
  className,
}: ListPaginationProps) {
  if (totalItems <= 0) return null;

  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const start = (safePage - 1) * pageSize + 1;
  const end = Math.min(totalItems, safePage * pageSize);
  const tokens = buildPageTokens(safePage, totalPages);

  return (
    <nav
      aria-label="分页导航"
      data-testid={testId}
      className={cn("mt-4 flex flex-wrap items-center justify-between gap-3 px-1 text-xs text-muted-foreground", className)}
    >
      <div className="flex items-center gap-3">
        <span className="tabular-nums">
          第 {start}–{end} 项，共 {totalItems} 项
        </span>
        {onPageSizeChange && (
          <div className="inline-flex items-center gap-1">
            {pageSizeOptions.map((size) => {
              const active = pageSize === size;
              return (
                <button
                  key={size}
                  type="button"
                  onClick={() => onPageSizeChange(size)}
                  className={`cursor-pointer rounded-md px-1.5 py-0.5 text-[11px] tabular-nums transition-colors ${
                    active
                      ? "bg-foreground/10 font-medium text-foreground"
                      : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground"
                  }`}
                >
                  {size}/页
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="flex items-center gap-1">
        <button
          type="button"
          aria-label="上一页"
          disabled={safePage <= 1}
          onClick={() => onPageChange(safePage - 1)}
          className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg border border-border/70 bg-background/80 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
        >
          <ChevronLeft className="size-3.5" />
        </button>

        {tokens.map((tok, idx) =>
          tok === "ellipsis" ? (
            <span key={`e-${idx}`} className="px-1 text-muted-foreground/60 select-none">
              …
            </span>
          ) : (
            <button
              key={tok}
              type="button"
              aria-current={tok === safePage ? "page" : undefined}
              onClick={() => onPageChange(tok)}
              className={`inline-flex h-7 min-w-7 cursor-pointer items-center justify-center rounded-lg px-2 text-xs tabular-nums transition-colors ${
                tok === safePage
                  ? "bg-foreground font-medium text-background"
                  : "border border-transparent text-muted-foreground hover:border-border/70 hover:bg-muted/70 hover:text-foreground"
              }`}
            >
              {tok}
            </button>
          ),
        )}

        <button
          type="button"
          aria-label="下一页"
          disabled={safePage >= totalPages}
          onClick={() => onPageChange(safePage + 1)}
          className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg border border-border/70 bg-background/80 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
        >
          <ChevronRight className="size-3.5" />
        </button>
      </div>
    </nav>
  );
}
