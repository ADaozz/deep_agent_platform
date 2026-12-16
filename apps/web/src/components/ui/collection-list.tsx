"use client";

import { AlertCircle, Loader2, Search, X } from "lucide-react";
import React from "react";

import { cn } from "@/lib/utils";

/** Shared primary pill CTA styling aligned to the GroupsHomeView header benchmark. */
export const COLLECTION_PRIMARY_CTA_CLASS =
  "inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-neutral-900 px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900";

export interface CollectionPageHeaderProps {
  title: string;
  description: string;
  action?: React.ReactNode;
  className?: string;
}

/**
 * Unified resource page header benchmark (Library, Groups, Workflows):
 * 24px semibold title, 14px muted subtitle, right-aligned pill primary CTA.
 */
export function CollectionPageHeader({
  title,
  description,
  action,
  className,
}: CollectionPageHeaderProps) {
  return (
    <div className={cn("flex flex-wrap items-center justify-between gap-3", className)}>
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight text-foreground">{title}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{description}</p>
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export interface CollectionFilterTab<T extends string = string> {
  id: T;
  label: string;
  count?: number;
}

export interface CollectionToolbarProps<T extends string = string> {
  searchValue: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder: string;
  searchAriaLabel?: string;
  searchTestId?: string;
  /** Optional dropdown filters (scope, type, source, etc.) */
  filters?: React.ReactNode;
  /** Optional right-side sort dropdown */
  sortControl?: React.ReactNode;
  /** Optional status pill tabs (e.g. All / Pinned / Archived) */
  tabs?: readonly CollectionFilterTab<T>[];
  activeTab?: T;
  onTabChange?: (tab: T) => void;
  tabListAriaLabel?: string;
  className?: string;
}

/**
 * Unified search, filter, status tab, and sort bar for resource collection pages.
 */
export function CollectionToolbar<T extends string = string>({
  searchValue,
  onSearchChange,
  searchPlaceholder,
  searchAriaLabel,
  searchTestId,
  filters,
  sortControl,
  tabs,
  activeTab,
  onTabChange,
  tabListAriaLabel = "状态筛选",
  className,
}: CollectionToolbarProps<T>) {
  return (
    <div className={cn("mt-6 flex flex-col gap-3", className)}>
      <div className="flex flex-col gap-2.5 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
          <div className="relative min-w-[200px] flex-1 sm:max-w-xs">
            <Search
              className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground/70"
              aria-hidden="true"
            />
            <input
              type="search"
              data-testid={searchTestId}
              aria-label={searchAriaLabel ?? searchPlaceholder}
              value={searchValue}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder={searchPlaceholder}
              className="h-9 w-full rounded-full border border-border/80 bg-background/80 pr-8 pl-9 text-sm text-foreground placeholder:text-muted-foreground/70 focus:border-foreground/30 focus:outline-none"
            />
            {searchValue && (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => onSearchChange("")}
                className="absolute top-1/2 right-2.5 -translate-y-1/2 cursor-pointer rounded-full p-0.5 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
          {filters}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 sm:justify-end">
          {tabs && tabs.length > 0 && onTabChange && (
            <div className="flex flex-wrap items-center gap-1 text-xs" role="tablist" aria-label={tabListAriaLabel}>
              {tabs.map((tab) => {
                const active = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => onTabChange(tab.id)}
                    className={cn(
                      "cursor-pointer rounded-full px-3 py-1.5 font-medium transition-colors",
                      active
                        ? "bg-foreground/10 text-foreground"
                        : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground",
                    )}
                  >
                    {tab.label}
                    {typeof tab.count === "number" && tab.count > 0 && (
                      <span className="ml-1 tabular-nums opacity-65">{tab.count}</span>
                    )}
                  </button>
                );
              })}
            </div>
          )}
          {sortControl}
        </div>
      </div>
    </div>
  );
}

/**
 * Flat Resource List container — crisp hairline separators directly on the workspace surface
 * without heavy outer card borders or tinted boxes.
 */
export function CollectionList({
  children,
  className,
  testId,
}: {
  children: React.ReactNode;
  className?: string;
  testId?: string;
}) {
  return (
    <div
      data-testid={testId}
      data-flat-resource-list="true"
      className={cn("divide-y divide-border/50", className)}
    >
      {children}
    </div>
  );
}

export interface CollectionRowProps extends Omit<React.ComponentProps<"div">, "children"> {
  leading: React.ReactNode;
  children: React.ReactNode;
  trailing?: React.ReactNode;
  actions?: React.ReactNode;
  active?: boolean;
  testId?: string;
}

/**
 * Unified flat resource row: consistent 36-40px leading icon column, primary/secondary
 * text hierarchy, subtle rounded hover highlight, right-side metadata, and action menu slot.
 */
export function CollectionRow({
  leading,
  children,
  trailing,
  actions,
  active = false,
  onClick,
  testId,
  className,
  ...rest
}: CollectionRowProps) {
  return (
    <div
      data-testid={testId}
      onClick={onClick}
      className={cn(
        "group/row flex items-center gap-3.5 rounded-xl px-3 py-3.5 transition-colors focus-visible:bg-foreground/[0.04] focus-visible:outline-none",
        onClick && "cursor-pointer",
        active ? "bg-foreground/[0.045]" : "hover:bg-foreground/[0.035]",
        className,
      )}
      {...rest}
    >
      <div className="flex size-10 shrink-0 items-center justify-center">{leading}</div>
      <div className="min-w-0 flex-1">{children}</div>
      {trailing && <div className="hidden shrink-0 sm:block">{trailing}</div>}
      {actions && <div className="shrink-0">{actions}</div>}
    </div>
  );
}

export function CollectionLoadingState({ label = "正在加载…" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-20 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin" />
      <span>{label}</span>
    </div>
  );
}

export function CollectionErrorState({
  title,
  detail,
  onRetry,
}: {
  title: string;
  detail?: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-border/60 px-6 py-16 text-center"
    >
      <AlertCircle className="size-6 text-destructive/80" />
      <div className="space-y-1">
        <p className="text-sm font-medium text-foreground">{title}</p>
        {detail && <p className="text-xs text-muted-foreground">{detail}</p>}
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="cursor-pointer rounded-full border border-border px-3.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
        >
          重试
        </button>
      )}
    </div>
  );
}

export function CollectionEmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon: React.ReactNode;
  title: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-dashed border-border/75 px-6 py-16 text-center">
      <span className="text-muted-foreground/45">{icon}</span>
      <div className="space-y-1">
        <p className="text-sm font-medium text-foreground">{title}</p>
        {description && <p className="text-xs text-muted-foreground">{description}</p>}
      </div>
      {action}
    </div>
  );
}
