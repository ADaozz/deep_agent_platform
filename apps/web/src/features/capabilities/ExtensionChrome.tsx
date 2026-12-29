"use client";

import {
  AlertCircle,
  Boxes,
  CheckCircle2,
  ChevronRight,
  GitBranch,
  Globe,
  Mail,
  MapPin,
  Plus,
  Search,
  Server,
  ShoppingBag,
  Terminal,
  TrendingUp,
  Webhook,
  X,
} from "lucide-react";
import React from "react";

import { cn } from "@/lib/utils";

/* -------------------------------------------------------------------------- */
/*  Toolbar & Layout Primitives (Mira-inspired calm desktop density)          */
/* -------------------------------------------------------------------------- */

export function ExtensionToolbar({
  left,
  searchQuery,
  onSearchChange,
  searchPlaceholder,
  actionLabel,
  onAction,
  actionDisabled,
}: {
  left?: React.ReactNode;
  searchQuery: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder: string;
  actionLabel?: string;
  onAction?: () => void;
  actionDisabled?: boolean;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 border-b border-black/[0.08] dark:border-white/[0.1]">
      <div className="flex min-w-0 items-end">{left}</div>
      <div className="flex flex-1 flex-wrap items-center justify-end gap-2 pb-2 sm:flex-none">
        <label className="relative flex w-full min-w-[160px] items-center sm:w-52">
          <Search
            className="pointer-events-none absolute left-2.5 size-3.5 text-muted-foreground"
            strokeWidth={1.75}
          />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder={searchPlaceholder}
            aria-label={searchPlaceholder}
            className="h-8 w-full rounded-lg border border-black/[0.1] bg-card pr-7 pl-8 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/75 focus:border-foreground/30 dark:border-white/[0.12] dark:bg-white/[0.04] dark:focus:border-white/30 [&::-webkit-search-cancel-button]:hidden"
          />
          {searchQuery && (
            <button
              type="button"
              aria-label="清除搜索"
              onClick={() => onSearchChange("")}
              className="absolute right-1.5 inline-flex size-5 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <X className="size-3" />
            </button>
          )}
        </label>

        {actionLabel && onAction && (
          <button
            type="button"
            disabled={actionDisabled}
            onClick={onAction}
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-black/[0.1] bg-card px-2.5 text-xs font-medium text-foreground transition-colors hover:border-black/[0.18] hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 dark:border-white/[0.12] dark:bg-white/[0.05] dark:hover:border-white/[0.22] dark:hover:bg-white/[0.09]"
          >
            <Plus className="size-3.5 text-muted-foreground" strokeWidth={1.75} />
            <span>{actionLabel}</span>
          </button>
        )}
      </div>
    </div>
  );
}

export function ExtensionSectionHeader({
  title,
  count,
  actionLabel,
  onAction,
  className,
}: {
  title: string;
  count?: number;
  actionLabel?: string;
  onAction?: () => void;
  className?: string;
}) {
  return (
    <div className={cn("flex items-center justify-between gap-3", className)}>
      <div className="flex items-baseline gap-2">
        <h3 className="text-[13px] font-semibold tracking-tight text-foreground">{title}</h3>
        {typeof count === "number" && (
          <span className="text-[12px] tabular-nums text-muted-foreground/80">{count}</span>
        )}
      </div>
      {actionLabel && onAction && (
        <button
          type="button"
          onClick={onAction}
          className="inline-flex items-center gap-0.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
        >
          <span>{actionLabel}</span>
          <ChevronRight className="size-3.5" />
        </button>
      )}
    </div>
  );
}

export function ExtensionGrid({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <div
      className={cn(
        "grid grid-cols-1 gap-2.5 @[500px]:grid-cols-2 @[860px]:grid-cols-3",
        className,
      )}
    >
      {children}
    </div>
  );
}

export function ExtensionSkeletonGrid({ count = 3 }: { count?: number }) {
  return (
    <ExtensionGrid>
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className="flex h-[84px] items-center gap-3 rounded-xl border border-black/[0.06] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]"
        >
          <div className="size-10 shrink-0 animate-pulse rounded-[10px] bg-black/[0.06] dark:bg-white/[0.08]" />
          <div className="min-w-0 flex-1 space-y-2">
            <div className="h-3.5 w-24 animate-pulse rounded bg-black/[0.06] dark:bg-white/[0.08]" />
            <div className="h-3 w-full animate-pulse rounded bg-black/[0.04] dark:bg-white/[0.05]" />
          </div>
        </div>
      ))}
    </ExtensionGrid>
  );
}

export function ExtensionFeedbackBanner({
  tone = "neutral",
  message,
  onDismiss,
  onRetry,
}: {
  tone?: "neutral" | "success" | "error";
  message: string;
  onDismiss?: () => void;
  onRetry?: () => void;
}) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn(
        "flex items-center justify-between gap-2.5 rounded-xl border px-3 py-2 text-xs",
        tone === "success"
          ? "border-emerald-500/25 bg-emerald-500/[0.08] text-emerald-700 dark:text-emerald-300"
          : tone === "error"
            ? "border-destructive/25 bg-destructive/[0.08] text-destructive"
            : "border-black/[0.08] bg-card text-foreground dark:border-white/[0.1] dark:bg-white/[0.05]",
      )}
    >
      <div className="flex min-w-0 items-center gap-2">
        {tone === "success" ? (
          <CheckCircle2 className="size-3.5 shrink-0" />
        ) : tone === "error" ? (
          <AlertCircle className="size-3.5 shrink-0" />
        ) : null}
        <span className="truncate">{message}</span>
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="rounded-md border border-current/20 px-2 py-0.5 text-[11px] font-medium hover:bg-black/[0.04] dark:hover:bg-white/[0.06]"
          >
            重试
          </button>
        )}
        {onDismiss && (
          <button
            type="button"
            aria-label="关闭提示"
            onClick={onDismiss}
            className="rounded-md p-0.5 opacity-70 hover:opacity-100"
          >
            <X className="size-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  Quiet Badges & Status Indicators                                          */
/* -------------------------------------------------------------------------- */

export function SourceBadge({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-[18px] shrink-0 items-center rounded-[5px] bg-black/[0.045] px-1.5 text-[10px] font-medium leading-none text-muted-foreground dark:bg-white/[0.08]",
        className,
      )}
    >
      {children}
    </span>
  );
}

export type StatusTone = "connected" | "warning" | "error" | "muted";

export function StatusDotLine({
  tone,
  label,
  muted,
}: {
  tone: StatusTone;
  label: string;
  muted?: boolean;
}) {
  return (
    <div className={cn("flex min-w-0 items-center gap-1.5 text-[11.5px] leading-4", muted ? "text-muted-foreground/75" : "text-muted-foreground")}>
      <span
        className={cn(
          "size-1.5 shrink-0 rounded-full",
          tone === "connected"
            ? "bg-emerald-500"
            : tone === "warning"
              ? "bg-amber-500"
              : tone === "error"
                ? "bg-rose-500"
                : "bg-muted-foreground/45",
        )}
      />
      <span className="truncate">{label}</span>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  Brand Icon Tiles (Connectors) & Soft Monogram Tiles (Skills)              */
/* -------------------------------------------------------------------------- */

function hashIndex(input: string, modulo: number): number {
  let hash = 0;
  for (let i = 0; i < input.length; i += 1) {
    hash = (hash * 31 + input.charCodeAt(i)) >>> 0;
  }
  return hash % modulo;
}

export function resolveConnectorBrandKey(slug: string, displayName: string, transport: string): string {
  const hay = `${slug} ${displayName}`.toLowerCase();
  if (hay.includes("163") || hay.includes("netease")) return "netease_mail";
  if (hay.includes("126")) return "netease_126";
  if (hay.includes("qq") && (transport === "smtp" || hay.includes("mail") || hay.includes("邮"))) return "qq_mail";
  if (hay.includes("parallel")) return "parallel";
  if (hay.includes("github")) return "github";
  if (hay.includes("gitlab")) return "gitlab";
  if (hay.includes("xiaohongshu") || hay.includes("小红书")) return "xiaohongshu";
  if (hay.includes("douyin") || hay.includes("抖音")) return "douyin";
  if (hay.includes("twitter") || hay.includes("x_twitter") || hay.includes("x.com")) return "x_twitter";
  if (hay.includes("dianping") || hay.includes("amap") || hay.includes("点评") || hay.includes("地图")) return "maps_reviews";
  if (hay.includes("taobao") || hay.includes("tmall") || hay.includes("jd.com") || hay.includes("电商")) return "ecommerce";
  if (hay.includes("feishu") || hay.includes("lark") || hay.includes("飞书")) return "feishu";
  if (hay.includes("dingtalk") || hay.includes("钉钉")) return "dingtalk";
  if (hay.includes("wecom") || hay.includes("企业微信")) return "wecom";
  if (transport === "smtp") return "smtp";
  if (transport === "http_session") return "browser";
  if (transport === "http_api") return "http_api";
  if (transport === "stdio") return "mcp_stdio";
  return "mcp_http";
}

export function BrandIconTile({
  brandKey,
  label,
  dimmed = false,
  size = "md",
}: {
  brandKey: string;
  label: string;
  dimmed?: boolean;
  size?: "md" | "lg";
}) {
  const tileSize = size === "lg" ? "size-11 rounded-xl" : "size-10 rounded-[10px]";
  const inner = (() => {
    switch (brandKey) {
      case "netease_mail":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-red-200/70 bg-red-50/70 text-[#C8161D] dark:border-red-500/20 dark:bg-red-500/10 dark:text-red-400", tileSize)}>
            <span className="font-sans text-[12px] font-bold tracking-tight">163</span>
          </div>
        );
      case "netease_126":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-rose-200/70 bg-rose-50/70 text-[#BE123C] dark:border-rose-500/20 dark:bg-rose-500/10 dark:text-rose-400", tileSize)}>
            <span className="font-sans text-[12px] font-bold tracking-tight">126</span>
          </div>
        );
      case "qq_mail":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-amber-200/80 bg-amber-50/85 text-amber-600 dark:border-amber-500/25 dark:bg-amber-500/15 dark:text-amber-300", tileSize)}>
            <Mail className="size-5" strokeWidth={1.75} />
          </div>
        );
      case "smtp":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-sky-200/80 bg-sky-50/80 text-sky-600 dark:border-sky-500/20 dark:bg-sky-500/12 dark:text-sky-300", tileSize)}>
            <Mail className="size-5" strokeWidth={1.7} />
          </div>
        );
      case "parallel":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-black/[0.08] bg-neutral-950 text-white dark:border-white/[0.14] dark:bg-white dark:text-neutral-950", tileSize)}>
            <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
              <path d="M7 6v12" />
              <path d="M12 4v16" />
              <path d="M17 6v12" />
            </svg>
          </div>
        );
      case "github":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-black/[0.08] bg-neutral-900 text-white dark:border-white/[0.12] dark:bg-white dark:text-neutral-900", tileSize)}>
            <svg viewBox="0 0 24 24" className="size-5" fill="currentColor">
              <path d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0 1 12 6.844a9.59 9.59 0 0 1 2.504.337c1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.02 10.02 0 0 0 22 12.017C22 6.484 17.522 2 12 2Z" />
            </svg>
          </div>
        );
      case "browser":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-teal-200/80 bg-teal-50/75 text-teal-600 dark:border-teal-500/20 dark:bg-teal-500/12 dark:text-teal-300", tileSize)}>
            <Globe className="size-5" strokeWidth={1.7} />
          </div>
        );
      case "http_api":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-blue-200/80 bg-blue-50/75 text-blue-600 dark:border-blue-500/20 dark:bg-blue-500/12 dark:text-blue-300", tileSize)}>
            <Webhook className="size-5" strokeWidth={1.7} />
          </div>
        );
      case "gitlab":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-orange-200/80 bg-orange-50/80 text-orange-600 dark:border-orange-500/25 dark:bg-orange-500/12 dark:text-orange-300", tileSize)}>
            <GitBranch className="size-5" strokeWidth={1.75} />
          </div>
        );
      case "xiaohongshu":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-rose-200/80 bg-rose-50/85 text-[#FF2442] dark:border-rose-500/25 dark:bg-rose-500/15 dark:text-rose-300", tileSize)}>
            <span className="font-sans text-[12px] font-bold tracking-tight">红书</span>
          </div>
        );
      case "x_twitter":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-black/[0.1] bg-neutral-950 text-white dark:border-white/[0.15] dark:bg-white dark:text-neutral-950", tileSize)}>
            <span className="font-sans text-[15px] font-bold leading-none">𝕏</span>
          </div>
        );
      case "douyin":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-zinc-300/80 bg-zinc-900 text-cyan-300 dark:border-cyan-500/30 dark:bg-zinc-900 dark:text-cyan-300", tileSize)}>
            <span className="font-sans text-[12px] font-bold tracking-tight">抖音</span>
          </div>
        );
      case "ecommerce":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-amber-200/80 bg-amber-50/85 text-amber-600 dark:border-amber-500/25 dark:bg-amber-500/15 dark:text-amber-300", tileSize)}>
            <ShoppingBag className="size-5" strokeWidth={1.75} />
          </div>
        );
      case "maps_reviews":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-emerald-200/80 bg-emerald-50/85 text-emerald-600 dark:border-emerald-500/25 dark:bg-emerald-500/15 dark:text-emerald-300", tileSize)}>
            <MapPin className="size-5" strokeWidth={1.75} />
          </div>
        );
      case "web_traffic":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-indigo-200/80 bg-indigo-50/80 text-indigo-600 dark:border-indigo-500/25 dark:bg-indigo-500/15 dark:text-indigo-300", tileSize)}>
            <TrendingUp className="size-5" strokeWidth={1.75} />
          </div>
        );
      case "mcp_stdio":
        return (
          <div className={cn("flex shrink-0 items-center justify-center border border-zinc-200/90 bg-zinc-100 text-zinc-700 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200", tileSize)}>
            <Terminal className="size-4.5" strokeWidth={1.75} />
          </div>
        );
      default: {
        const clean = (label || "M").trim();
        const isGeneric = brandKey === "mcp_http" && !/^[a-z0-9]/i.test(clean);
        const initial = clean.slice(0, 1).toUpperCase();
        const palettes = [
          "border-slate-200/90 bg-slate-50 text-slate-700 dark:border-slate-700/80 dark:bg-slate-800/80 dark:text-slate-200",
          "border-indigo-200/75 bg-indigo-50/70 text-indigo-700 dark:border-indigo-500/25 dark:bg-indigo-500/12 dark:text-indigo-300",
          "border-sky-200/75 bg-sky-50/70 text-sky-700 dark:border-sky-500/25 dark:bg-sky-500/12 dark:text-sky-300",
          "border-emerald-200/75 bg-emerald-50/70 text-emerald-700 dark:border-emerald-500/25 dark:bg-emerald-500/12 dark:text-emerald-300",
        ];
        const palette = palettes[hashIndex(clean, palettes.length)];
        return (
          <div className={cn("flex shrink-0 items-center justify-center border font-semibold", palette, tileSize)}>
            {brandKey === "mcp_http" && isGeneric ? (
              <Server className="size-4.5" strokeWidth={1.7} />
            ) : (
              <span className="text-[15px] leading-none">{initial}</span>
            )}
          </div>
        );
      }
    }
  })();

  return <div className={cn("shrink-0 transition-opacity", dimmed && "opacity-45 grayscale")}>{inner}</div>;
}

const SKILL_TILE_PALETTES = [
  "bg-[#F3EEFC] text-[#6D47C7] ring-[#6D47C7]/10 dark:bg-[#2B233D] dark:text-[#C4B1F8] dark:ring-[#C4B1F8]/15",
  "bg-[#EEF4FC] text-[#2B62B8] ring-[#2B62B8]/10 dark:bg-[#1E293B] dark:text-[#93C5FD] dark:ring-[#93C5FD]/15",
  "bg-[#FDF1EC] text-[#C2542D] ring-[#C2542D]/10 dark:bg-[#35241E] dark:text-[#FDBA94] dark:ring-[#FDBA94]/15",
  "bg-[#ECF7F3] text-[#1F7A5E] ring-[#1F7A5E]/10 dark:bg-[#1A2E28] dark:text-[#86EFAC] dark:ring-[#86EFAC]/15",
  "bg-[#F4F3F6] text-[#52525B] ring-black/[0.06] dark:bg-white/[0.08] dark:text-zinc-200 dark:ring-white/[0.08]",
] as const;

export function SkillMonogramTile({
  name,
  slug,
  dimmed = false,
  size = "md",
  icon,
}: {
  name: string;
  slug?: string;
  dimmed?: boolean;
  size?: "md" | "lg";
  icon?: React.ReactNode;
}) {
  const key = (slug || name || "s").toLowerCase();
  let paletteIdx = hashIndex(key, SKILL_TILE_PALETTES.length);
  if (key.includes("docx") || key.includes("word")) paletteIdx = 1;
  else if (key.includes("pptx") || key.includes("ppt") || key.includes("slide")) paletteIdx = 2;
  else if (key.includes("xlsx") || key.includes("sheet") || key.includes("excel")) paletteIdx = 3;
  else if (key.includes("pdf") || key.includes("eval") || key.includes("review")) paletteIdx = 0;

  const glyph = (name || slug || "S").trim().slice(0, 1).toUpperCase();
  const tileSize = size === "lg" ? "size-11 rounded-xl text-[18px]" : "size-10 rounded-[10px] text-[16px]";

  return (
    <div
      className={cn(
        "flex shrink-0 items-center justify-center font-semibold ring-1 transition-opacity",
        SKILL_TILE_PALETTES[paletteIdx],
        tileSize,
        dimmed && "opacity-45 grayscale",
      )}
    >
      {icon ?? <span>{glyph || <Boxes className="size-4" />}</span>}
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  Shared Helpers                                                            */
/* -------------------------------------------------------------------------- */

export function scopeLabel(scope: string): string {
  if (scope === "builtin") return "内置";
  if (scope === "organization") return "组织";
  if (scope === "project") return "项目";
  return "个人";
}

export function skillSourceLabel(sourceType?: string | null, scope?: string): string | null {
  if (scope === "builtin" || sourceType === "builtin") return "内置";
  if (sourceType === "git") return "Git";
  if (sourceType === "zip") return "ZIP";
  if (sourceType === "builder") return "提炼";
  if (sourceType === "upload") return "自定义";
  return null;
}

export function formatBytes(bytes?: number | null): string | null {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes <= 0) return null;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatShortDate(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
