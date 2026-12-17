"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, Download, GitBranch, Info, Loader2, MoreHorizontal } from "lucide-react";
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { CopyMessageButton } from "@/components/chat/CopyMessageButton";
import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { type AuthSession, type MessageItem, fetchRunTraceDetail } from "@/lib/api";
import { cn } from "@/lib/utils";

const ACTION_BTN_CLASS =
  "inline-flex size-7 items-center justify-center rounded-[6px] text-muted-foreground transition-[opacity,color,background-color] hover:bg-black/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:hover:bg-muted";

function formatDuration(ms: number | null | undefined): string | null {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return null;
  const sec = ms / 1000;
  if (sec < 10) return `${sec.toFixed(1)}s`;
  const rounded = Math.round(sec);
  if (rounded < 60) return `${rounded}s`;
  return `${Math.floor(rounded / 60)}m ${String(rounded % 60).padStart(2, "0")}s`;
}

function downloadMarkdown(msg: MessageItem) {
  if (!msg.content || typeof document === "undefined") return;
  const blob = new Blob([msg.content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `message-${msg.node_id.slice(0, 12)}.md`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}

export function MessageInfoModal({
  msg,
  fullTimestamp,
}: {
  msg: MessageItem;
  fullTimestamp: string;
} & ModalComponentProps<void>) {
  const duration = formatDuration(msg.duration_ms);
  const totalTokens =
    msg.usage?.total_tokens ??
    ((msg.usage?.input_tokens ?? 0) + (msg.usage?.output_tokens ?? 0) || null);

  return (
    <div className="min-w-0 space-y-4" data-testid="message-info-modal">
      <div className="flex items-center gap-2 pr-8">
        <Info className="size-4 text-muted-foreground" strokeWidth={1.5} />
        <h2 className="text-base font-semibold">消息信息</h2>
      </div>
      <dl className="divide-y divide-border/70 rounded-xl border border-border/80 text-xs">
        {fullTimestamp && (
          <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
            <dt className="text-muted-foreground">时间</dt>
            <dd className="tabular-nums text-foreground">{fullTimestamp}</dd>
          </div>
        )}
        {duration && (
          <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
            <dt className="text-muted-foreground">耗时</dt>
            <dd className="tabular-nums text-foreground">{duration}</dd>
          </div>
        )}
        {totalTokens != null && totalTokens > 0 && (
          <div className="flex items-start justify-between gap-4 px-3.5 py-2.5">
            <dt className="text-muted-foreground">Token 用量</dt>
            <dd className="text-right tabular-nums text-foreground">
              <div>总计 {totalTokens.toLocaleString()}</div>
              {msg.usage && (
                <div className="mt-0.5 text-[11px] text-muted-foreground">
                  {[
                    msg.usage.input_tokens ? `输入 ${msg.usage.input_tokens.toLocaleString()}` : "",
                    msg.usage.output_tokens ? `输出 ${msg.usage.output_tokens.toLocaleString()}` : "",
                    msg.usage.reasoning_tokens ? `思考 ${msg.usage.reasoning_tokens.toLocaleString()}` : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
              )}
            </dd>
          </div>
        )}
        <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
          <dt className="text-muted-foreground">节点 ID</dt>
          <dd className="truncate font-mono text-[11px] text-foreground">{msg.node_id}</dd>
        </div>
        {msg.run_id && (
          <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
            <dt className="text-muted-foreground">运行 ID</dt>
            <dd className="truncate font-mono text-[11px] text-foreground">{msg.run_id}</dd>
          </div>
        )}
      </dl>
    </div>
  );
}

export function ExecutionDetailModal({
  session,
  runId,
  durationMs,
}: {
  session: AuthSession;
  runId: string;
  durationMs?: number | null;
} & ModalComponentProps<void>) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["run-trace-detail", runId],
    queryFn: () => fetchRunTraceDetail(session, runId),
    staleTime: 60_000,
  });

  const duration = formatDuration(durationMs);

  return (
    <div className="min-w-0 space-y-4" data-testid="execution-detail-modal">
      <div className="flex items-center justify-between gap-2 pr-8">
        <div className="flex items-center gap-2">
          <Activity className="size-4 text-muted-foreground" strokeWidth={1.5} />
          <h2 className="text-base font-semibold">执行详情</h2>
        </div>
        {duration && <span className="text-xs tabular-nums text-muted-foreground">{duration}</span>}
      </div>

      {isLoading ? (
        <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
          <Loader2 className="size-4 animate-spin" />
          加载执行记录...
        </div>
      ) : error ? (
        <div className="rounded-xl border border-border/80 px-3.5 py-4 text-xs text-muted-foreground">
          无法加载执行详情
        </div>
      ) : !data || data.items.length === 0 ? (
        <div className="rounded-xl border border-border/80 px-3.5 py-4 text-xs text-muted-foreground">
          本轮回复无额外工具执行步骤
        </div>
      ) : (
        <div className="max-h-[60dvh] space-y-2 overflow-y-auto pr-1">
          {data.items.map((item, itemIdx) => {
            if (item.kind === "thinking") {
              return (
                <div
                  key={`thinking-${item.sequence}-${itemIdx}`}
                  className="rounded-xl border border-border/80 px-3.5 py-2.5 text-xs"
                >
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <span className="font-medium text-foreground">思考过程</span>
                    <span className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      thinking
                    </span>
                  </div>
                  <p className="whitespace-pre-wrap text-[11px] leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">
                    {item.text}
                  </p>
                </div>
              );
            }
            if (item.kind === "search") {
              return (
                <div
                  key={`search-${item.sequence}-${itemIdx}`}
                  className="rounded-xl border border-border/80 px-3.5 py-2.5 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-foreground [overflow-wrap:anywhere]">{item.summary}</span>
                    <span className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      {item.search_kind === "web" ? "联网检索" : "文档检索"}
                    </span>
                  </div>
                  {item.source_count > 0 && (
                    <div className="mt-1 text-[11px] text-muted-foreground">
                      命中 {item.source_count} 条来源
                    </div>
                  )}
                </div>
              );
            }
            return (
              <div
                key={item.step_id ?? `step-${item.sequence}-${itemIdx}`}
                className="rounded-xl border border-border/80 px-3.5 py-2.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-foreground [overflow-wrap:anywhere]">{item.summary}</span>
                  <span className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                    {item.phase}
                  </span>
                </div>
                {item.commands && item.commands.length > 0 && (
                  <div className="mt-2 space-y-1">
                    {item.commands.map((cmd, idx) => (
                      <div
                        key={cmd.id || `cmd-${idx}`}
                        className="rounded-lg bg-muted/60 px-2.5 py-1.5 font-mono text-[11px] text-muted-foreground [overflow-wrap:anywhere]"
                      >
                        {cmd.label}
                      </div>
                    ))}
                  </div>
                )}
                {item.file_diffs && item.file_diffs.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {item.file_diffs.map((diff, idx) => (
                      <span
                        key={`diff-${idx}`}
                        className="rounded-md bg-muted/60 px-2 py-0.5 font-mono text-[11px] text-muted-foreground"
                      >
                        {diff.filename} (+{diff.added}/-{diff.removed})
                      </span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function MessageActionBar({
  msg,
  timestamp,
  inlineStatus,
  onFork,
  onInspectExecution,
  onShowInfo,
}: {
  msg: MessageItem;
  timestamp: { label: string; full: string };
  inlineStatus?: React.ReactNode;
  onFork?: (nodeId: string) => void;
  onInspectExecution?: (msg: MessageItem) => void;
  onShowInfo?: (msg: MessageItem) => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPos, setMenuPos] = useState<{ top: number; left: number; placement: "top" | "bottom" } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const portalMenuRef = useRef<HTMLDivElement>(null);

  const updateMenuPosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger || typeof window === "undefined") return;
    const rect = trigger.getBoundingClientRect();
    const menuWidth = 176;
    const estimatedHeight = 132;
    const spaceBelow = window.innerHeight - rect.bottom;
    const openAbove = spaceBelow < estimatedHeight && rect.top > estimatedHeight;
    const left = Math.max(8, Math.min(rect.left, window.innerWidth - menuWidth - 8));
    setMenuPos({
      left,
      top: openAbove ? rect.top - 6 : rect.bottom + 6,
      placement: openAbove ? "top" : "bottom",
    });
  }, []);

  useLayoutEffect(() => {
    if (!menuOpen) {
      setMenuPos(null);
      return;
    }
    updateMenuPosition();
  }, [menuOpen, updateMenuPosition]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (triggerRef.current?.contains(target) || portalMenuRef.current?.contains(target)) {
        return;
      }
      setMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    const onViewportChange = () => updateMenuPosition();
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("scroll", onViewportChange, true);
    window.addEventListener("resize", onViewportChange);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("scroll", onViewportChange, true);
      window.removeEventListener("resize", onViewportChange);
    };
  }, [menuOpen, updateMenuPosition]);

  const subtleActionClass = menuOpen
    ? "opacity-100"
    : "opacity-60 group-hover/message:opacity-100 group-focus-within/message:opacity-100";

  if (msg.role === "user") {
    return (
      <div
        className="mt-1.5 flex min-h-7 flex-wrap items-center justify-end gap-1.5"
        data-testid="user-message-actions"
      >
        {inlineStatus}
        <div className="flex items-center gap-1">
          {msg.content && <CopyMessageButton text={msg.content} className={subtleActionClass} />}
        </div>
        {timestamp.label && (
          <time
            dateTime={msg.created_at}
            title={timestamp.full}
            className="text-[13px] leading-5 tabular-nums text-muted-foreground/75"
          >
            {timestamp.label}
          </time>
        )}
      </div>
    );
  }

  const menuContent =
    menuOpen && (
      <div
        ref={portalMenuRef}
        role="menu"
        aria-label="消息更多操作"
        style={
          menuPos
            ? {
                position: "fixed",
                left: menuPos.left,
                top: menuPos.top,
                transform: menuPos.placement === "top" ? "translateY(-100%)" : undefined,
              }
            : undefined
        }
        className="z-50 min-w-44 rounded-xl border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
      >
        <button
          type="button"
          role="menuitem"
          disabled={!msg.content}
          onClick={() => {
            setMenuOpen(false);
            downloadMarkdown(msg);
          }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-muted disabled:opacity-40"
        >
          <Download className="size-3.5 text-muted-foreground" strokeWidth={1.5} />
          <span>导出为 Markdown</span>
        </button>
        {msg.run_id && onInspectExecution && (
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenuOpen(false);
              onInspectExecution(msg);
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
          >
            <Activity className="size-3.5 text-muted-foreground" strokeWidth={1.5} />
            <span>查看执行详情</span>
          </button>
        )}
        {onShowInfo && (
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenuOpen(false);
              onShowInfo(msg);
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-muted"
          >
            <Info className="size-3.5 text-muted-foreground" strokeWidth={1.5} />
            <span>消息信息</span>
          </button>
        )}
      </div>
    );

  return (
    <div
      className="mt-2 flex min-h-7 flex-wrap items-center gap-1.5"
      data-testid="assistant-message-actions"
    >
      <div className="flex items-center gap-1">
        {msg.content && <CopyMessageButton text={msg.content} className={subtleActionClass} />}
        {onFork && (
          <button
            type="button"
            title="从此创建分支"
            aria-label="从此创建分支"
            onClick={() => onFork(msg.node_id)}
            className={cn(ACTION_BTN_CLASS, subtleActionClass)}
          >
            <GitBranch className="size-4" strokeWidth={1.5} />
          </button>
        )}
        <div className="relative">
          <button
            ref={triggerRef}
            type="button"
            title="更多操作"
            aria-label="更多操作"
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((prev) => !prev)}
            className={cn(ACTION_BTN_CLASS, subtleActionClass, menuOpen && "bg-muted text-foreground")}
          >
            <MoreHorizontal className="size-4" strokeWidth={1.5} />
          </button>
          {menuContent && (typeof document !== "undefined" ? createPortal(menuContent, document.body) : menuContent)}
        </div>
      </div>
      {timestamp.label && (
        <time
          dateTime={msg.created_at}
          title={timestamp.full}
          className="text-[13px] leading-5 tabular-nums text-muted-foreground/75"
        >
          {timestamp.label}
        </time>
      )}
    </div>
  );
}
